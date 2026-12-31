"""FastAPI app for zaofu local Web dashboard (F-WEB-MVP-01).

Endpoints:
  GET /                         → React/Vite dist when built, else static/index.html
  GET /assets/<file>            → React/Vite built assets when present
  GET /static/<file>            → static/<file>
  GET /api/state                → kanban + features + cost + workers snapshot
  GET /api/snapshot             → React workbench snapshot with seq/project/runtime
  GET /api/views/tasks          → TaskView[] (Feishu projection reused)
  GET /api/views/workers        → Agent View worker/session cockpit projection
  GET /api/views/recent         → recent N event payloads
  GET /api/progress             → progress.md raw markdown
  GET /api/instructions/{role}  → role.md (read-only)
  GET /api/briefings/{name}     → briefing markdown by filename
  GET /api/cost                 → per-role + total cost
  GET /api/stream               → SSE tail of events.jsonl

State is read fresh on every request (no in-memory caching). zaofu's
write volume is low enough that re-reading kanban.json / events.jsonl
on each call is fine and avoids cache invalidation bugs.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

import yaml
from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles

from zf import __version__
from zf.core.config.schema import ZfConfig
from zf.core.config.project_context import ProjectContext, resolve_project_context
from zf.core.cost.tracker import CostTracker
from zf.core.events.factory import event_log_from_project
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.package_source import installed_local_source_root
from zf.core.safety import PathGuard
from zf.core.security.redaction import redact_event, redact_obj
from zf.core.feature.store import FeatureStore
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path
from zf.core.skills.provenance import LOCKFILE_NAME, read_skill_metadata, resolve_skill
from zf.core.task.lifecycle import derive_phase
from zf.core.task.kanban_projection import (
    kanban_column_projection,
    workflow_projection,
)
from zf.core.task.schema import Task, TaskContract, TaskEvidence
from zf.core.task.store import TaskStore
from zf.core.trace.diagnostics import _safe_trace_id
from zf.cli.flow import build_flow_intent
from zf.integrations.feishu.views import TaskView
from zf.runtime.workflow_delivery import build_flow_submit_preview
from zf.runtime.workflow_intake import build_flow_intake
from zf.runtime.run_archive import (
    RunArchiveError,
    RunProjector,
    read_run_detail,
    read_run_events,
    read_task_runs,
    validate_run_id,
)
from zf.runtime.kanban_proposals import PROPOSAL_EVENT
from zf.autoresearch.projection import project_autoresearch_state
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.channel_contracts import (
    CHANNEL_DISCUSSION_MODES,
    validate_channel_member_contract,
)
from zf.runtime.agent_live import project_agent_live
from zf.runtime.assignment_route import project_assignment_routes
from zf.runtime.automation_projection import AUTOMATIONS, project_automations
from zf.runtime.execution_route import (
    project_execution_route,
    project_route_summary,
)
from zf.runtime.gate_projection import project_gate_projection
from zf.runtime.hook_registry import project_hook_registry
from zf.runtime.kanban_agent_summary import project_kanban_agent_summary
from zf.runtime.channel_prd_context import canonical_channel_prd_context
from zf.runtime.channel_prd_context import (
    workflow_context_from_payload,
)
from zf.runtime.channel_profiles import public_channel_profile_catalog
from zf.web.projections.workspace import empty_runtime_projection as _empty_runtime_projection
from zf.web.kanban_channel_context import kanban_channel_group_context
from zf.web.projections.board_summary import board_snapshot_summary
from zf.web.projections.page_sync import page_response
from zf.runtime.channel_workflow_authority import (
    bind_task_channel_authority,
    channel_workflow_authority_error,
)
from zf.runtime.light_prd_admission import blocking_writer_limits
from zf.runtime.workflow_route_catalog import workflow_route_catalog
from zf.runtime.operator_reliability import (
    project_agent_cockpit,
    project_mutation_audit,
    project_recovery_catalog,
    project_worktree_drift_audit,
)
from zf.runtime.pause_lifecycle import project_pause_lifecycle
from zf.core.workspace.web_account import LocalAccount
from zf.web.local_login import LocalLoginMiddleware, current_grant
from zf.web.human_decision_action import DECISIONS as _HUMAN_DECISION_ACTIONS
from zf.web.provider_action import PROVIDER_ACTIONS, handle_provider_action
from zf.runtime.provider_capabilities import (
    project_provider_capabilities,
    provider_capability_for_backend,
)
from zf.runtime.project_spine_review import project_spine_review_insight
from zf.runtime.workflow_spine_projection import read_spine_explain
from zf.runtime.agent_session_stream import AgentSessionIdentity, AgentSessionStreamEmitter
from zf.runtime.live_delta_bus import live_delta_bus_for_writer
from zf.runtime.provider_permissions import (
    KANBAN_AGENT_DEFAULT_PERMISSION_PROFILE,
    normalize_kanban_permission_profile,
    KANBAN_AGENT_PERMISSION_PROFILES,
    emit_provider_permission_snapshot,
)
from zf.core.workspace import (
    ProjectInitializer,
    ProjectResolver,
    RuntimeManager,
    WorkspaceProject,
    WorkspaceRegistry,
    project_lifecycle,
    stable_project_id,
)
from zf.runtime.workdirs import WorkdirManager
from zf.runtime.worker_reply_binding import reply_operation_fields
from zf.web.operator_contract import (
    CANONICAL_ACTIONS,
    KANBAN_AGENT_ALLOWED_ACTIONS,
    KANBAN_AGENT_CAPABILITIES,
    KANBAN_AGENT_FORBIDDEN_CAPABILITIES,
    PROJECT_OPERATOR_CONTROLLED_ACTIONS,
    kanban_agent_boundary,
    kanban_agent_evidence_model,
    kanban_agent_shared_context,
    kanban_agent_status_model,
)
from zf.web.project_init_policy import draft_project_init_config
from zf.web.project_init_service import (
    apply_project_profile_overlay,
    initialize_admitted_project,
    inspect_workspace_project_path,
    managed_greenfield,
)
from zf.web.headless_agent import (
    KanbanHeadlessAgent,
    canonical_headless_backend,
)
from zf.web.headless_turn_observability import (
    HeadlessDeltaEmitter as _HeadlessDeltaEmitter,
    classify_headless_failure,
    classify_headless_result,
    kanban_turn_timing_payload as _kanban_turn_timing_payload,
)
from zf.web.proposal_extraction import (
    default_validate_payload,
    extract_action_proposal,
)
from zf.web import plan_runtime, terminal_routes
from zf.web.webchat_execution_bridge import (
    bind_channel_conversation,
    handle_headless_kanban_agent_chat as _handle_headless_kanban_agent_chat,
    headless_stream_flush_interval_s as _headless_stream_flush_interval_s,
    kanban_agent_sidecar_threshold_bytes as _kanban_agent_sidecar_threshold_bytes,
    prepare_headless_runtime_context,
    resume_durable_webchat_turn,
    safe_dispatch_next_durable_webchat_queue,
    schedule_durable_webchat_recovery,
)
from zf.web.provider_dev_chat import (
    handle_agent_session_cancel,
    handle_provider_dev_chat,
)
from zf.web.long_run_truth_routes import read_long_run_truth as _read_long_run_truth
from zf.web.headless_recovery import reconcile_kanban_startup
from zf.web.collaboration_action_validation import validate_collaboration_action_payload
from zf.web.channel_workflow_legacy_route import (
    run_legacy_channel_workflow_route,
)
from zf.web.operator_session import OperatorSessionManager
from zf.web.perf import (
    record_timing,
    response_size_from_headers,
    route_pattern,
    should_record_path,
    summarize_timings,
    timing_log_path,
)


_STATIC_DIR = Path(__file__).parent / "static"
# --- P1 seam 1: moved read-side projections (re-exported verbatim) ----
from zf.web.projections.common import (  # noqa: F401
    _GitResult,
    _resolve_project_root_for_state,
    _snapshot_cache_seconds,
    _default_project_id,
    _default_workspace_project,
    _active_workspace_project_id,
    _no_default_project_payload,
    _artifact_ref_warnings_from_events,
    _first_artifact_ref_path,
    _deep_kanban_enabled,
    _cost,
    _empty_queue_role_summary,
    _age_seconds,
    _parent_role_from_instance,
    _instance_origin,
    _attention_state_needs_operator,
    _clear_context_attention,
    _derive_lifecycle_state,
    _derive_attention_state,
    _allowed_worker_actions,
    _attention_from_provider_stop_reason,
    _payload_first_string,
    _payload_context_ratio,
    _briefing_paths_for_instance,
    _display_path,
    _canonical_operator_backend,
    _action_payload,
    _action_request_identity,
    _payload_hash,
    _is_lifecycle_probe_request,
    _emit_action_completed,
    _action_failed,
    _optional_str,
    _string_list,
    _read_jsonl_dicts,
    _append_jsonl,
    _raw_event_has_task_id,
    _cost_by_instance,
    _empty_cost_summary,
    _git,
    _git_branch_or_ref,
    _git_commit,
    _git_dirty,
    _payload_ref,
    _payload_mentions,
    _first_nonempty,
    _read_json_file,
    _sha256_file,
    _truthy,
    _positive_int,
    _is_failed_event,
    _is_blocked_event,
    _parse_search_query,
    _matches_task_filters,
    _matches_event_filters,
    _read_events_with_seq,
    _line_count,
    _event_global_seq,
)
from zf.web.projections.request_util import (  # noqa: F401
    StandaloneCsrfMiddleware,
    _request_json,
    _idempotency_path,
    _reserve_idempotency_key,
    _complete_idempotency_key,
    _web_passcode_configured,
    _request_client_id,
    _web_unlock_rate_limit,
    _web_trusted_session_enabled,
    _web_trusted_session_nonloopback_override,
    _bearer_token,
    _sse_event,
    _sse_gap,
    _parse_cursor,
)
from zf.web.projections.summaries import (  # noqa: F401
    _safe_snapshot_projection,
    _provider_health_projection,
    _safe_task_progress_projection,
    _safe_task_capsule_projection,
    _safe_task_operations_projection,
    _safe_task_run_panel_projection,
    _safe_handoff_summary_projection,
    _metrics_snapshot_projection,
    _features,
    _delivery_features,
    _feature_index,
    _delivery_feature_title,
    _delivery_feature_statuses,
    _archive_tasks,
    _safe_run_dir,
    _safe_session_segment,
    _skills,
    _safe_token,
    _refs_from_events,
)
from zf.web.projections.events import (  # noqa: F401
    _EVENT_LOG_RUN_ID,
    events_read_days as _events_read_days,
    _trace_detail,
    _fleet_stats_projection,
    _event_log_run_summary,
    _traces,
    _event_signal_summary,
    _events_page,
    _diagnostics,
    _search,
    _events_with_seq,
    _event_log_fingerprint,
    _events_with_exact_task_id,
    _trace_id_from_events,
    _event_to_dict,
    _last_event_by_actor,
    _active_task_by_instance,
    _stage_summary,
    _recent_events,
    _tail_events,
)
from zf.web.projections.workflow_graph import (  # noqa: F401
    _workflow_judge_configured,
    _workflow_terminal_success_event,
    _workflow_stage,
    _workflow_graph,
)
from zf.web.projections.operator import (  # noqa: F401
    _operator_skills_available,
    _operator_task_evidence,
    _operator_backend_options,
    _light_operator_agent_surface,
    _operator_backend_capabilities,
    _default_operator_backend,
    _operator_backend_available,
    _operator_backend_command_available,
    _operator_session_id,
    _operator_action_command,
)
from zf.web.projections.runs import (  # noqa: F401
    _runtime_snapshots,
    _run_projector,
    _runs_index,
    _active_runs,
    _run_detail,
    _run_events,
    _run_scorecard,
    _run_fanouts,
    _runtime_instance_retired,
)
from zf.web.projections.agents import (  # noqa: F401
    _NEXT_EVENT_BY_TYPE,
    _ORCHESTRATOR_ATTENTION_EVENTS,
    _workers,
    _agent_view_queue_projection,
    _agent_view_role_capacity,
    _agent_view_waiting_role,
    _agent_view_next_expected_event,
    _roles,
    _agent_classification,
    _worker_signal_index,
    _agent_debug_projection,
    _workdirs,
    project_reader_snapshots,
    _role_sessions_data,
    _role_session_meta,
    _role_session_ids,
    _worker_states,
    _workdir_for_instance,
    _workdir_projection,
)
from zf.web.projections.fanouts import (  # noqa: F401
    _candidate_detail,
    _fanout_detail,
    _fanout_child_projection,
    _fanout_progress,
    _fanout_trigger_projection,
    _candidates,
    _candidate_manifest,
    _fanout_manifest,
    _fanouts,
    _requested_fanout_id,
)
from zf.web.projections.tasks import (  # noqa: F401
    _TASK_TIMELINE_CACHE,
    _TASK_TIMELINE_CACHE_MAX,
    _task_counts,
    _task_detail,
    _task_timeline,
    _task_artifact_refs,
    _task_diff,
    _kanban,
    _kanban_column,
    _task_source_from_events,
    _task_evidence_badges,
    _task_fanout_projection,
    _task_runs,
    _task_id_from_payload,
    _task_contract_from_payload,
    _task_updates_from_payload,
    _task_has_completion_gate_evidence,
    _task_metadata_payload,
    _task_priority,
    _task_evidence_from_payload,
    _ship_blockers,
    _task_events_with_seq,
    _task_briefing,
    _task_index_with_archive,
    _task_views,
)
from zf.web.projections.workspace import (  # noqa: F401
    _workspace_project_payload,
    _workspace_projects_payload,
    _resolve_api_project,
    _project_initialized,
    _ensure_project_initialized,
    _project_uninitialized_payload,
    _workspace_channel_summary,
    _workspace_automation_summary,
    _project_action_envelope,
    _projection_reply_if_requested,
)
from zf.web import workflow_request_routes
from zf.web.assets import web_repo_root
_PACKAGE_REPO_ROOT = Path(__file__).resolve().parents[3]
_INSTALLED_SOURCE_ROOT = installed_local_source_root()
_REPO_ROOT = web_repo_root(
    _PACKAGE_REPO_ROOT,
    _INSTALLED_SOURCE_ROOT,
)
_REACT_DIST_DIR = _REPO_ROOT / "web" / "dist"
_react_dist_missing_warned = False

_SLOW_REQUEST_WARN_MS = 2000.0
_SERVER_STARTED_AT = datetime.now(timezone.utc).isoformat()


def _server_git_commit() -> str:
    try:
        import subprocess

        return subprocess.run(
            ["git", "-C", str(_REPO_ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except Exception:
        return ""


_SERVER_GIT_COMMIT = _server_git_commit()
_ACTION_ALIASES = {
    *PROVIDER_ACTIONS,
    "dispatch",
    "dispatch-task",
    "rerun-verify",
    "request-verify",
    "rerun-task",
    "request-review",
    "rebuild-candidate",
    "ship",
    "ship-candidate",
    "suspend",
    "pause-agent",
    "resume",
    "resume-agent",
    "mark-blocked",
    "chat-orchestrator",
    "operator-intent-create",
    "operator.intent.create",
    "operator-intent-approve",
    "operator.intent.approve",
    "operator-intent-reject",
    "operator.intent.reject",
    "kanban-plan-apply",
    "candidate-recovery-decision",
    "replan-approve",
    "replan.approve",
    "replan-defer",
    "replan.defer",
    "replan-reject",
    "replan.reject",
    "plan-approve",
    "plan.approve",
    "plan-reject",
    "plan.reject",
    "human-decision-approve-controlled-action",
    "human-decision-request-autoresearch",
    "human-decision-safe-halt",
    "human-decision-dismiss",
    "agent-session-cancel",
    "cancel-agent-session",
    "agent.session.cancel",
    "start-collaboration",
    "request-fanout",
    "start-operator-session",
    "create-task",
    "kanban-proposal-dismiss",
    "capture-regression-case",
    "replay-regression-case",
    "update-task",
    "decompose-feature",
    "link-evidence",
    "archive-task",
    "cleanup-workdir",
    "worker-reply",
    "reply-worker",
    "worker-respawn",
    "respawn-worker",
    "worker-drain",
    "drain-worker",
    "channel-create",
    "channel.create",
    "channel-new",
    "channel-create-from-template",
    "channel.create_from_template",
    "channel.template.create",
    "channel-create-and-start",
    "channel.create_and_start",
    "channel.setup.apply",
    "channel-discussion-start",
    "channel.discussion.start",
    "channel-set-leader",
    "channel.leader.set",
    "channel-post-message",
    "channel-invite-member",
    "channel-profile-register",
    "channel.add_member",
    "channel-add-member",
    "channel-update-member-permission",
    "channel.member.permission",
    "channel.member.permission.update",
    "channel-remove-member",
    "channel.member.remove",
    "channel-remove-agent",
    "channel-delete",
    "channel.delete",
    "channel-clear-history",
    "channel.history.clear",
    "channel-synthesis",
    "channel-synthesis-request",
    "channel.synthesis.request",
    "channel-question-resolve", "channel.question.resolve",
    "channel-consensus-confirm", "channel.consensus.confirm",
    "channel-consensus-block", "channel.consensus.block",
    "channel-drain-replies",
    "channel-mark-read",
    "channel.mark_read",
    "channel-pin-message",
    "channel.message.pin",
    "channel-handoff",
    "channel.handoff",
    "channel-discussion-mode",
    "channel.discussion_mode",
    "channel-owner-report", "channel-prd-evaluate",
    "channel.owner_report.request",
    "channel-owner-report-request",
    "workflow-invoke",
    "workflow.invoke",
    "workflow-start",
    "workflow.start",
    "research-start",
    "research.start",
    "research.fanout.start",
    "research-adopt",
    "research.adopt",
    "workflow-request",
    "project-git-baseline",
    "task-host-assist",
    "child-rebuild",
    "candidate-continue",
    "workflow.request",
    "task-workflow-start",
    "task.workflow.start",
    "workflow.route.start",
    "workflow-submit",
    "workflow.submit",
    "workflow-cancel",
    "workflow.cancel",
    "run-pause",
    "run.pause",
    "run-resume",
    "run.resume",
    "run-cancel",
    "run.cancel",
    "workflow-reject",
    "workflow.reject",
    "workflow-batch-resume",
    "workflow.batch.resume",
    "candidate-rework-apply",
    "candidate.rework.apply",
    "idea-to-product",
    "idea.to_product",
    "productize-idea",
    "assignment-propose",
    "assignment.propose",
    "assignment-intent",
    "automation-run",
    "automation.run",
    "automation.run.manual",
    "run-automation",
    "maintenance-prepare",
    "maintenance.prepare",
    "maintenance_prepare",
    "attention-ack",
    "attention.ack",
    "attention-snooze",
    "attention.snooze",
    "attention-resolve",
    "attention.resolve",
    "attention-feedback",
    "attention.feedback",
    "attention-escalate",
    "attention.escalate",
    "inbox-item-read",
    "inbox-all-read",
    "provider-dev-chat-start",
    "provider.dev_chat.start",
    "provider-dev-chat-send",
    "provider.dev_chat.send",
    "provider-dev-chat-stop",
    "provider.dev_chat.stop",
    "workflow-config-propose",
    "workflow.config.propose",
    "workflow-config-validate",
    "workflow.config.validate",
    "workflow-config-apply",
    "workflow.config.apply",
    "runtime-stop",
    "runtime.stop",
    "runtime-restart",
    "runtime.restart",
    "runtime-resume",
    "runtime.resume",
    "failure-closeout",
    "failure.closeout",
    "failure.materialize.closeout",
    "failure-closeout-activate",
    "failure.closeout.activate",
    "failure.activate.closeout",
    "stage-replan-new-generation",
    "stage.replan.new_generation",
    "real-e2e-run",
    "real.e2e.run",
    "real_e2e.run",
    "run-contract-review",
    "run.contract.review",
}
# Moved verbatim to operator_contract.CANONICAL_ACTIONS (kept import-aliased
# so every existing _CANONICAL_ACTIONS reference keeps working).
_CANONICAL_ACTIONS = CANONICAL_ACTIONS
_ALLOWED_WEB_ACTIONS = set(_ACTION_ALIASES) | set(PROJECT_OPERATOR_CONTROLLED_ACTIONS) | set(CANONICAL_ACTIONS)
_CHANNEL_DISCUSSION_MODES = CHANNEL_DISCUSSION_MODES
_OPERATOR_MANAGERS: dict[str, OperatorSessionManager] = {}
_WEB_SESSION_COOKIE = "zf_web_session"
_WEB_SESSIONS: dict[str, float] = {}
_WEB_UNLOCK_FAILURES: dict[str, list[float]] = {}




def create_app(
    state_dir: Path,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
    *,
    default_project_enabled: bool = True,
    read_only: bool = False,
    local_account: LocalAccount | None = None,
) -> FastAPI:
    """Build a FastAPI app reading state from ``state_dir`` (.zf path).

    Factory pattern keeps the app stateless across tests — each test
    gets a fresh app pointing at its own tmp .zf.
    """
    app = FastAPI(title="zaofu dashboard", version=__version__)
    from zf.integrations.controller.access import install_access
    app.add_middleware(StandaloneCsrfMiddleware)
    if local_account is not None:
        app.add_middleware(LocalLoginMiddleware, account=local_account, read_only=read_only)
    install_access(app, read_only=read_only)
    from zf.web.dashboard_projection import register_pending_handler
    register_pending_handler(app)
    from zf.web.projection_worker import active_worker, register_projection_worker
    register_projection_worker(app)
    state_dir = Path(state_dir).resolve()
    project_root = _resolve_project_root_for_state(state_dir, project_root)
    app.state.kanban_agent_recovery = reconcile_kanban_startup(state_dir, config=config)
    app.state.webchat_recovery_scheduled = 0 if read_only else schedule_durable_webchat_recovery(
        state_dir=state_dir,
        project_root=project_root,
        config=config,
        chat_handler=_handle_chat_orchestrator,
    )
    default_project_id = (
        _default_project_id(config=config, project_root=project_root)
        if default_project_enabled else ""
    )
    default_project_opened_at = datetime.now(timezone.utc).isoformat()

    from functools import partial
    from zf.web.main_bot_handoff import install_handoff_guard
    resolve_chat_project = partial(
        _resolve_api_project, default_project_id=default_project_id, default_state_dir=state_dir,
        default_config=config, default_project_root=project_root,
    )
    install_handoff_guard(app, resolve_chat_project, _web_mutation_auth_error, _web_session_cookie)
    from zf.web.schedules import register_schedules
    from zf.web.integration_routes import register_integrations
    for register in (register_schedules, register_integrations):
        register(app, resolve_chat_project, _web_mutation_auth_error, _web_session_cookie,
                 default_id=default_project_id, default_state=state_dir, read_only=read_only)
    app.include_router(workflow_request_routes.build_workflow_request_router(
        default_project_id=default_project_id,
        default_state_dir=state_dir,
        default_config=config,
        default_project_root=project_root,
        mutation_auth_error=_web_mutation_auth_error,
        session_cookie=_web_session_cookie, read_only=read_only,
    ))
    from zf.web.channel_attachment_routes import build_channel_attachment_router
    app.include_router(build_channel_attachment_router(resolve_ctx=lambda project_id: _resolve_api_project(project_id, default_project_id=default_project_id, default_state_dir=state_dir, default_config=config, default_project_root=project_root), mutation_auth_error=_web_mutation_auth_error, session_cookie=_web_session_cookie))
    from zf.web.webchat_routes import build_webchat_router
    from zf.web.webchat_runtime import durable_webchat_enabled

    def dispatch_queue(context: Any, source_turn: dict[str, Any]) -> dict[str, Any] | None:
        if not durable_webchat_enabled():
            return None
        return safe_dispatch_next_durable_webchat_queue(
            state_dir=context.state_dir,
            writer=EventWriter(event_log_from_project(context.state_dir, config=context.config)),
            durable_run=source_turn, backend=str(source_turn.get("backend") or ""),
            permission_profile=normalize_kanban_permission_profile(source_turn.get("permission_profile")),
            project_root=context.project_root, config=context.config, chat_handler=_handle_chat_orchestrator,
        )

    app.include_router(build_webchat_router(
        resolve_ctx=resolve_chat_project,
        mutation_auth_error=_web_mutation_auth_error,
        session_cookie=_web_session_cookie,
        resume_turn=(
            lambda context, turn, interaction: resume_durable_webchat_turn(
                context,
                turn,
                interaction,
                chat_handler=_handle_chat_orchestrator,
            )
            if durable_webchat_enabled()
            else None
        ),
        dispatch_queue=dispatch_queue,
    ))
    from zf.web.main_bot_routes import build_main_bot_router
    app.include_router(build_main_bot_router(dispatch_queue=dispatch_queue, resolve_ctx=resolve_chat_project, default_project_id=default_project_id, mutation_auth_error=_web_mutation_auth_error, session_cookie=_web_session_cookie, web_action=_web_action))
    from zf.web.delivery_workbench_routes import build_delivery_workbench_router
    app.include_router(build_delivery_workbench_router(resolve_ctx=lambda project_id: _resolve_api_project(project_id, default_project_id=default_project_id, default_state_dir=state_dir, default_config=config, default_project_root=project_root)))
    from zf.web.artifact_query_routes import build_artifact_query_router

    app.include_router(build_artifact_query_router(
        state_dir=state_dir,
        project_root=project_root,
        config=config,
        resolve_ctx=lambda project_id: _resolve_api_project(project_id,
            default_project_id=default_project_id, default_state_dir=state_dir,
            default_config=config, default_project_root=project_root),
    ))
    from zf.web.channel_delivery_routes import build_channel_delivery_router

    app.include_router(build_channel_delivery_router(
        default_project_id=default_project_id,
        default_state_dir=state_dir,
        default_config=config,
        default_project_root=project_root,
    ))

    react_dist = _react_dist_dir()
    react_assets = react_dist / "assets" if react_dist is not None else None
    from zf.web.favicon import register_favicon_routes
    register_favicon_routes(app, react_assets)

    if react_assets is not None and react_assets.exists():
        app.mount(
            "/assets",
            StaticFiles(directory=react_assets),
            name="react-assets",
        )

    if _STATIC_DIR.exists():
        app.mount(
            "/static", StaticFiles(directory=_STATIC_DIR), name="static",
        )

    snapshot_cache: dict[str, tuple[float, dict[str, Any]]] = {}
    snapshot_lock = threading.Lock()

    # Project-scoped snapshot cache: fingerprint-valid + short TTL, single-flight
    # per key. The dashboard's slow tail (light median 8.2s, worst 58s in the
    # timing log) was convoys of identical snapshot builds serializing on the
    # GIL; repeat pulls of an unchanged log now return in O(1).
    project_snapshot_cache: dict[str, tuple[float, tuple[int, int], dict[str, Any]]] = {}
    project_snapshot_locks: dict[str, threading.Lock] = {}
    project_snapshot_guard = threading.Lock()

    def _with_session_overlay(data: dict[str, Any], token: str | None) -> dict[str, Any]:
        """Cached snapshots are token-agnostic; only runtime.web_session and
        actions.requires_token depend on the caller's session — patch those."""
        web_session = _web_session_projection(token)
        result = dict(data)
        runtime = dict(result.get("runtime") or {})
        runtime["web_session"] = web_session
        actions = dict(runtime.get("actions") or {})
        actions["requires_token"] = web_session.get("mode") == "token_required"
        actions["mutation_mode"] = _web_mutation_mode()
        actions["mutation_enabled"] = _web_action_authorization_available()
        runtime["actions"] = actions
        result["runtime"] = runtime
        return result

    def _build_project_snapshot(sd: Path, *, slice_name: str, cfg, root, key: str, fingerprint) -> dict[str, Any]:
        with project_snapshot_guard:
            lock = project_snapshot_locks.setdefault(key, threading.Lock())
        with lock:
            entry = project_snapshot_cache.get(key)
            ttl = max(_snapshot_cache_seconds(), 5.0)
            if (
                entry is not None and entry[1] == fingerprint
                and time.monotonic() - entry[0] <= ttl
            ):
                return entry[2]
            data = _snapshot_slice(
                sd,
                slice_name=slice_name,
                config=cfg,
                project_root=root,
                web_session_token=None,
            )
            project_snapshot_cache[key] = (time.monotonic(), fingerprint, data)
            while len(project_snapshot_cache) > 24:
                project_snapshot_cache.pop(next(iter(project_snapshot_cache)))
            return data

    def _cached_project_snapshot(sd: Path, *, slice_name: str, cfg, root, token) -> dict[str, Any]:
        if slice_name in {"board", "observability-summary"}:
            from zf.web.dashboard_projection import snapshot as dashboard_snapshot
            return _with_session_overlay(dashboard_snapshot(sd, slice_name=slice_name, config=cfg, project_root=root or sd.parent, worker=active_worker(app)), token)
        key = f"{sd}::{slice_name}"
        fingerprint = _event_log_fingerprint(sd)
        ttl = max(_snapshot_cache_seconds(), 5.0)
        entry = project_snapshot_cache.get(key)
        now = time.monotonic()
        if entry is not None and entry[1] == fingerprint:
            # Fingerprint-identical events: serve immediately. Past the TTL,
            # non-event inputs (tmux/git probes) may have drifted — refresh in
            # the background instead of making the request pay (this also lets
            # startup prewarm survive: a hard TTL evicted it before first use).
            if now - entry[0] > ttl:
                threading.Thread(
                    target=_build_project_snapshot,
                    kwargs=dict(sd=sd, slice_name=slice_name, cfg=cfg, root=root,
                                key=key, fingerprint=fingerprint),
                    name="zf-snapshot-refresh",
                    daemon=True,
                ).start()
            return _with_session_overlay(entry[2], token)
        data = _build_project_snapshot(
            sd, slice_name=slice_name, cfg=cfg, root=root, key=key, fingerprint=fingerprint,
        )
        return _with_session_overlay(data, token)

    # R6-4: compress large JSON payloads (multi-hundred-KB snapshots). SSE
    # endpoints (…/stream) are excluded — chunked event delivery must not be
    # buffered/re-framed by compression.
    from starlette.middleware.gzip import GZipMiddleware

    class _GzipSkipSSE(GZipMiddleware):
        async def __call__(self, scope, receive, send):
            if scope.get("type") == "http" and str(scope.get("path", "")).endswith("/stream"):
                await self.app(scope, receive, send)
                return
            await super().__call__(scope, receive, send)

    app.add_middleware(_GzipSkipSSE, minimum_size=1024)

    @app.middleware("http")
    async def web_api_timing_middleware(request: Request, call_next):
        path = request.url.path
        if not should_record_path(path):
            return await call_next(request)
        started = time.perf_counter()
        app.state.last_api_request_monotonic = time.monotonic()
        status_code = 500
        response = None
        try:
            response = await call_next(request)
            status_code = int(getattr(response, "status_code", 500) or 500)
            return response
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            record_timing(
                state_dir,
                method=request.method,
                path=path,
                route=route_pattern(request),
                status_code=status_code,
                elapsed_ms=elapsed_ms,
                response_bytes=response_size_from_headers(response.headers) if response is not None else None,
            )
            if elapsed_ms > _SLOW_REQUEST_WARN_MS:
                # The timing log had no consumer — regressions stayed invisible
                # until someone happened to feel the lag. Make slow paths loud.
                print(
                    f"warning: slow web request {request.method} {path} "
                    f"took {elapsed_ms / 1000.0:.1f}s (status {status_code})",
                    file=sys.stderr,
                )

    # ---- health / version stamp ----
    # Two incidents this week served week-old code invisibly (a 22h-old server
    # process predating a perf merge; a 1.5-day-stale web/dist). /health makes
    # "which code is this server actually running" a one-curl question.

    @app.get("/readyz")
    def readyz() -> dict:
        return {"ok": True}

    @app.get("/health")
    def health() -> JSONResponse:
        dist = _react_dist_dir()
        dist_mtime = ""
        if dist is not None:
            try:
                index = dist / "index.html"
                dist_mtime = datetime.fromtimestamp(
                    index.stat().st_mtime, tz=timezone.utc,
                ).isoformat()
            except OSError:
                dist_mtime = ""
        return JSONResponse({
            "ok": True,
            "git_commit": _SERVER_GIT_COMMIT,
            "started_at": _SERVER_STARTED_AT,
            "dist_index_mtime": dist_mtime,
            "state_dir": str(state_dir),
            "projection_worker": app.state.projection_worker.status(),
        })

    from zf.web.observability import register_observability_routes

    register_observability_routes(
        app,
        state_dir=state_dir,
        config=config,
        default_project_id=default_project_id,
        default_project_root=project_root,
        resolve_api_project=_resolve_api_project,
    )

    # ---- HTML root ----

    @app.get("/")
    def root() -> FileResponse:
        index = _ui_index()
        if not index.exists():
            raise HTTPException(500, "web UI index missing")
        # no-cache: index.html references hashed bundles; a heuristically
        # cached index keeps serving week-old JS after a rebuild ("页面还是旧的").
        # Hashed assets under /assets stay long-cacheable.
        return FileResponse(
            index,
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )

    # ---- Snapshot endpoints ----

    @app.get("/api/state")
    def state() -> JSONResponse:
        if not default_project_id:
            return JSONResponse(_no_default_project_payload(), status_code=409)
        return JSONResponse({
            "tasks": _kanban(state_dir, config=config, project_root=project_root),
            "archive_tasks": _archive_tasks(state_dir, include_active=False, config=config),
            "delivery_features": (_delivery_rows := _delivery_features(state_dir, config=config)),
            "features": _features(state_dir, delivery_features=_delivery_rows),
            "cost": _cost(state_dir),
            "workers": _workers(state_dir, config=config),
            "state_dir": str(state_dir),
        })

    @app.get("/api/snapshot")
    def snapshot(request: Request) -> JSONResponse:
        if not default_project_id:
            return JSONResponse(_no_default_project_payload(), status_code=409)
        if not _project_initialized(state_dir):
            return JSONResponse(
                _project_uninitialized_payload(
                    project_id=default_project_id,
                    state_dir=state_dir,
                    project_root=project_root,
                ),
                status_code=409,
            )
        web_session_token = _web_session_cookie(request)
        cache_key = web_session_token or ""
        ttl = _snapshot_cache_seconds()
        with snapshot_lock:
            cached = snapshot_cache.get(cache_key)
            now = time.monotonic()
            if cached is not None and now - cached[0] <= ttl:
                return JSONResponse(cached[1])
            data = _snapshot(
                state_dir,
                config=config,
                project_root=project_root,
                web_session_token=web_session_token,
            )
            snapshot_cache[cache_key] = (time.monotonic(), data)
            return JSONResponse(data)

    @app.get("/api/snapshot/light")
    def snapshot_light(request: Request) -> JSONResponse:
        if not default_project_id:
            return JSONResponse(_no_default_project_payload(), status_code=409)
        if not _project_initialized(state_dir):
            return JSONResponse(
                _project_uninitialized_payload(
                    project_id=default_project_id,
                    state_dir=state_dir,
                    project_root=project_root,
                ),
                status_code=409,
            )
        return JSONResponse(_snapshot_slice(
            state_dir,
            slice_name="light",
            config=config,
            project_root=project_root,
            web_session_token=_web_session_cookie(request),
        ))

    @app.get("/api/kanban-agent/summary")
    def kanban_agent_summary() -> JSONResponse:
        if not default_project_id:
            return JSONResponse(_no_default_project_payload(), status_code=409)
        if not _project_initialized(state_dir):
            return JSONResponse(
                _project_uninitialized_payload(
                    project_id=default_project_id,
                    state_dir=state_dir,
                    project_root=project_root,
                ),
                status_code=409,
            )
        return JSONResponse(project_kanban_agent_summary(
            state_dir,
            config=config,
            project_root=project_root,
            project_id=default_project_id,
        ))

    @app.get("/api/web/perf/summary")
    def web_perf_summary(limit: int = 2000) -> JSONResponse:
        return JSONResponse(summarize_timings(state_dir, limit=limit))

    @app.get("/api/workspace/projects")
    def workspace_projects(request: Request) -> Response:
        return _etag_json(_workspace_projects_payload(
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
            default_project_opened_at=default_project_opened_at,
        ), request)

    @app.get("/api/workspace/overview")
    def workspace_overview() -> JSONResponse:
        return JSONResponse(_workspace_overview_payload(
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
            default_project_opened_at=default_project_opened_at,
        ))

    @app.get("/api/workspace/onboarding")
    def workspace_onboarding() -> JSONResponse:
        from zf.web.cloud_preflight import cloud_preflight, cloud_start
        from zf.integrations.controller.binding import managed_config
        from zf.core.workspace.onboarding import (
            detect_backends,
            mixed_backends_available,
            read_onboarding,
        )
        from zf.runtime.env_preflight import check_tmux

        managed = managed_config()
        state = read_onboarding()
        backends = detect_backends()
        tmux = check_tmux()
        checks = [{"name": tmux.name, "ok": tmux.ok, "detail": tmux.detail}, *cloud_preflight(managed)]
        start = cloud_start(managed, state, backends, checks)
        return JSONResponse({
            "schema_version": state.schema_version,
            "show_welcome": state.show_welcome,
            "completed": state.completed,
            "skipped": state.skipped,
            "step": state.step,
            "backend": state.backend,
            "primary_backend": state.backend or (start["assistant"] if start else ""),
            **({"cloud_start": start} if start else {}),
            "verify_backend": state.verify_backend,
            "private_project_root": str(managed.project_root) if managed and managed.hosting == "cloud" else None,
            "mixed_enabled": state.mixed_enabled,
            "mixed_available": mixed_backends_available(backends),
            "notifications": state.notifications,
            "backends": backends,
            "preflight": checks,
        })

    @app.get("/api/workspace/bootstrap/inspect")
    def workspace_bootstrap_inspect(
        request: Request,
        root: str = "",
        backend: str = "claude",
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        from zf.core.workspace.bootstrap_inspect import inspect_project

        auth_response = _web_mutation_auth_response(
            "workspace-bootstrap-inspect",
            request=request,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
        )
        if auth_response is not None:
            return auth_response
        if not root.strip():
            raise HTTPException(status_code=400, detail="root required")
        return JSONResponse(inspect_project(root, backend=backend or "claude"))

    @app.post("/api/workspace/onboarding")
    def workspace_onboarding_update(
        payload: dict,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        from zf.core.workspace.onboarding import apply_action

        auth_response = _web_mutation_auth_response(
            "workspace-onboarding-update",
            request=request,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
        )
        if auth_response is not None:
            return auth_response
        action = str((payload or {}).get("action") or "")
        if action not in {"step", "complete", "skip", "reset"}:
            raise HTTPException(status_code=400, detail="invalid onboarding action")
        if (
            "mixed_enabled" in (payload or {})
            and not isinstance((payload or {}).get("mixed_enabled"), bool)
        ):
            raise HTTPException(
                status_code=400,
                detail="mixed_enabled must be a boolean",
            )
        raw_step = (payload or {}).get("step")
        try:
            state = apply_action(
                action,
                step=int(raw_step) if isinstance(raw_step, (int, float, str)) and str(raw_step).strip().lstrip("-").isdigit() else None,
                backend=str(
                    (payload or {}).get("primary_backend")
                    or (payload or {}).get("backend")
                    or ""
                ),
                mixed_enabled=(
                    bool((payload or {}).get("mixed_enabled"))
                    if "mixed_enabled" in (payload or {}) else None
                ),
                notifications=str((payload or {}).get("notifications") or ""),
                verify_backend=str((payload or {}).get("verify_backend") or ""),
                now=datetime.now(timezone.utc).isoformat(),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse({
            "ok": True,
            "show_welcome": state.show_welcome,
            "completed": state.completed,
            "skipped": state.skipped,
            "step": state.step,
            "primary_backend": state.backend,
            "verify_backend": state.verify_backend,
            "mixed_enabled": state.mixed_enabled,
        })

    @app.post("/api/workspace/projects/validate-path")
    async def workspace_validate_path(
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        auth_response = _web_mutation_auth_response(
            "workspace-project-validate-path",
            request=request,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
        )
        if auth_response is not None:
            return auth_response
        body, status_code = inspect_workspace_project_path(await _request_json(request))
        return JSONResponse(body, status_code=status_code)

    @app.post("/api/workspace/projects/register")
    async def workspace_register_project(
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        auth_error = _web_mutation_auth_error(
            "workspace-project-register",
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
        )
        if auth_error:
            status_code = int(auth_error.pop("_status_code", 403))
            return JSONResponse(auth_error, status_code=status_code)
        payload = await _request_json(request)
        raw_root = str(payload.get("root") or "").strip()
        if not raw_root:
            return JSONResponse({
                "ok": False,
                "status": "invalid_payload",
                "reason": "root is required",
            }, status_code=422)
        root = Path(raw_root).expanduser()
        workspace = str(payload.get("workspace") or "default")
        display_name = str(
            payload.get("display_name")
            or payload.get("name")
            or ""
        ).strip()
        try:
            from zf.integrations.controller.binding import project_directory
            workspace = project_directory(root, workspace)
            context = resolve_project_context(cwd=root, require_config=True)
            project_directory(root, workspace, context.config.project.state_dir)
            project = WorkspaceRegistry(workspace=workspace).upsert_context(
                context,
                display_name=display_name,
            )
        except Exception as exc:
            return JSONResponse({
                "ok": False,
                "status": "invalid_project",
                "reason": str(exc),
            }, status_code=422)
        return JSONResponse({
            "ok": True,
            "status": "registered",
            "project": _workspace_project_payload(project),
        })

    @app.post("/api/workspace/projects/init")
    async def workspace_init_project(
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        auth_error = _web_mutation_auth_error(
            "workspace-project-init",
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
        )
        if auth_error:
            status_code = int(auth_error.pop("_status_code", 403))
            return JSONResponse(auth_error, status_code=status_code)
        payload = await _request_json(request)
        raw_root = str(payload.get("root") or "").strip()
        if not raw_root:
            return JSONResponse({
                "ok": False,
                "status": "invalid_payload",
                "reason": "root is required",
            }, status_code=422)
        preset_arg = str(payload.get("preset") or "") or None
        flow_kind = str(payload.get("kind") or payload.get("request_kind") or "").strip().lower()
        implicit_admission = not preset_arg and not flow_kind
        admission_inspection: dict[str, Any] | None = None
        admission_action = ""
        if implicit_admission:
            admission_inspection, status_code = inspect_workspace_project_path(payload)
            if status_code != 200:
                return JSONResponse({**admission_inspection, "status": "init_failed"}, status_code=status_code)
            admission_action = str(
                (admission_inspection.get("admission") or {}).get("action") or ""
            )
            if admission_action == "blocked":
                return JSONResponse({
                    "ok": False,
                    "status": "admission_blocked",
                    "reason": (
                        (admission_inspection.get("admission") or {}).get("reason")
                        or "project admission blocked"
                    ),
                    "inspection": admission_inspection,
                }, status_code=422)
            if admission_action in {"open", "register"}:
                return JSONResponse({
                    "ok": False,
                    "status": "already_initialized",
                    "reason": "project state is already initialized",
                    "inspection": admission_inspection,
                }, status_code=409)
        root = Path(raw_root).expanduser()
        if implicit_admission and not (root / "zf.yaml").exists():
            flow_kind = "prd"
        if flow_kind and flow_kind not in {"multi", "issue", "prd", "refactor"}:
            return JSONResponse({
                "ok": False,
                "status": "invalid_payload",
                "reason": "kind must be one of multi, issue, prd, refactor",
            }, status_code=422)
        if "mixed_enabled" in payload and not isinstance(
            payload.get("mixed_enabled"),
            bool,
        ):
            return JSONResponse({
                "ok": False,
                "status": "invalid_payload",
                "reason": "mixed_enabled must be a boolean",
            }, status_code=422)
        generated_config = None
        if flow_kind:
            try:
                generated_config = draft_project_init_config(
                    payload=payload,
                    root=root,
                    flow_kind=flow_kind,
                    inherit_onboarding=implicit_admission,
                )
            except ValueError as exc:
                return JSONResponse({
                    "ok": False,
                    "status": "invalid_payload",
                    "reason": str(exc),
                }, status_code=422)
            preset_arg = None
        try:
            from zf.integrations.controller.binding import project_directory
            project_directory(root, str(payload.get("workspace") or "default"),
                              generated_config.state_dir if generated_config else payload.get("state_dir"))
            canonical_init = (
                implicit_admission and admission_action == "initialize_project"
            ) or managed_greenfield(root, payload, flow_kind)
        except Exception as exc:
            return JSONResponse({"ok": False, "status": "init_failed", "reason": str(exc)}, status_code=422)
        if generated_config is not None and canonical_init:
            body, status_code = initialize_admitted_project(
                payload=payload,
                root=root,
                generated_config=generated_config,
                admission_inspection=admission_inspection or {"root_exists": root.exists()},
            )
            return JSONResponse(body, status_code=status_code)
        if generated_config is not None:
            root.mkdir(parents=True, exist_ok=True)
            (root / "zf.yaml").write_text(
                yaml.safe_dump_all(
                    generated_config.documents,
                    sort_keys=False,
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
        # A validated prod flow archetype → write its yaml directly, skip preset gen.
        if preset_arg:
            from zf.core.profile.flows import is_flow_id, read_flow_yaml
            if is_flow_id(preset_arg):
                flow_text = read_flow_yaml(preset_arg)
                if flow_text is not None:
                    root.mkdir(parents=True, exist_ok=True)
                    (root / "zf.yaml").write_text(flow_text, encoding="utf-8")
                    # Controller flows reference sibling common/ profile+skill
                    # assets; copy them so profile_sources aren't dangling
                    # (CLI `zf profile bootstrap` does the same via this helper).
                    from zf.core.profile.apply import materialize_flow_assets

                    materialize_flow_assets(preset_arg, root, config_path=root / "zf.yaml")
                preset_arg = None
        if admission_inspection is not None:
            inspected_state_dir = Path(
                str(admission_inspection.get("state_dir_resolved") or "")
            )
            if (
                inspected_state_dir.is_dir()
                and not any(inspected_state_dir.iterdir())
            ):
                try:
                    inspected_state_dir.rmdir()
                except OSError:
                    # A concurrent writer won the admission/init race. Leave
                    # the directory in place so ProjectInitializer fails closed.
                    pass
        try:
            if generated_config is not None:
                from zf.core.profile.apply import materialize_project_assets
                materialize_project_assets(generated_config.controller_id, root)
            result = ProjectInitializer(
                workspace=str(payload.get("workspace") or "default"),
            ).initialize(
                cwd=root,
                explicit_state_dir=payload.get("state_dir"),
                force=bool(payload.get("force")),
                preset=preset_arg,
                with_instruction_docs=not bool(payload.get("skip_instruction_docs")),
                workspace_register=True,
                create_root=True,
                notes=str(payload.get("notes") or ""),
                instruction_stack=str(payload.get("stack") or ""),
                instruction_surface=str(payload.get("surface") or ""),
            )
        except Exception as exc:
            return JSONResponse({
                "ok": False,
                "status": "init_failed",
                "reason": str(exc),
            }, status_code=422)
        profile_applied = None
        if bool(payload.get("apply_profile")):
            profile_applied = apply_project_profile_overlay(
                root,
                stack=str(payload.get("stack") or ""),
                surface=str(payload.get("surface") or ""),
                scale=str(payload.get("scale") or ""),
                scaffold=bool(payload.get("scaffold")),
                intent=str(payload.get("intent") or "build"),
            )
        # 备注写入已在共享 initializer 内完成(与 CLI `zf init --notes` 同路径)。
        notes_written = result.notes_applied or None
        return JSONResponse({
            "ok": True,
            "status": "initialized",
            "state_dir": str(result.state_dir),
            "instruction_docs": {
                "created": list(result.instruction_docs.created),
                "updated": list(result.instruction_docs.updated),
                "skipped": list(result.instruction_docs.skipped),
                "profile": result.instruction_docs.profile,
            },
            # onboarding 与 CLI init 对齐(入口打通):
            "git_hook": result.git_hook_status,
            "setup_suggestion": result.setup_suggestion or None,
            "profile": profile_applied,
            "notes": notes_written,
            "kind": generated_config.flow_kind if generated_config else "",
            "project_metadata": (
                {
                    "name": generated_config.project_name,
                    "description": generated_config.project_description,
                }
                if generated_config else None
            ),
            "provider_policy": (
                {
                    "primary_backend": generated_config.primary_backend,
                    "mixed_enabled": generated_config.mixed_enabled,
                    "verify_backend": generated_config.verify_backend,
                }
                if generated_config else None
            ),
            "controller_id": generated_config.controller_id if generated_config else "",
            "config_generated": generated_config.config_generated if generated_config else (
                "preset" if preset_arg else "existing"
            ),
            "project": (
                _workspace_project_payload(result.registered_project)
                if result.registered_project is not None else None
            ),
        }, status_code=201)

    @app.post("/api/workspace/projects/{project_id}/touch")
    def workspace_touch_project(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        auth_response = _web_mutation_auth_response(
            "workspace-project-touch",
            request=request,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
        )
        if auth_response is not None:
            return auth_response
        touched = WorkspaceRegistry().touch(project_id)
        if touched is None and project_id == default_project_id and default_project_id:
            registry = WorkspaceRegistry()
            registry.upsert(
                _default_workspace_project(
                    project_id=default_project_id,
                    state_dir=state_dir,
                    config=config,
                    project_root=project_root,
                )
            )
            touched = registry.touch(project_id)
        if touched is None:
            raise HTTPException(404, f"project {project_id!r} is not registered")
        return JSONResponse({
            "ok": True,
            "status": "touched",
            "project": _workspace_project_payload(touched),
        })

    @app.delete("/api/workspace/projects/{project_id}")
    def workspace_remove_project(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        auth_error = _web_mutation_auth_error(
            "workspace-project-remove",
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
        )
        if auth_error:
            status_code = int(auth_error.pop("_status_code", 403))
            return JSONResponse(auth_error, status_code=status_code)
        # The server's own default project is re-injected into every project
        # listing (see _workspace_projects_payload), so removing it from the
        # registry is a silent no-op. Reject it honestly instead.
        if default_project_id and project_id in {"default", default_project_id}:
            return JSONResponse({
                "ok": False,
                "status": "server_default",
                "project_id": project_id,
                "reason": (
                    "cannot remove the project the server was started with; "
                    "restart `zf web` (or use --workspace-only) to drop it"
                ),
            }, status_code=409)
        from zf.integrations.controller.project_admission import remove_registered_project
        try:
            removed = remove_registered_project(project_id)
        except (RuntimeError, ValueError, OSError):
            return JSONResponse({
                "ok": False, "status": "project_removal_pending",
                "reason": "Project removal could not be confirmed. Retry after active work finishes.",
            }, status_code=409)
        return JSONResponse({
            "ok": removed,
            "status": "removed" if removed else "not_found",
            "project_id": project_id,
        }, status_code=200 if removed else 404)

    def _etag_json(payload, request: Request) -> Response:
        """JSONResponse + ETag/304. The snapshot cache serves the same object
        until its fingerprint changes, so repeat polls hit 304 and skip both
        transfer and client-side parse. Build policy is unchanged (the cache
        layer still owns rebuilds)."""
        body = json.dumps(
            payload, ensure_ascii=False, allow_nan=False,
            indent=None, separators=(",", ":"),
        ).encode("utf-8")
        etag = '"' + hashlib.md5(body).hexdigest() + '"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return Response(content=body, media_type="application/json", headers={"ETag": etag})

    @app.get("/api/projects/{project_id}/snapshot")
    def project_snapshot(project_id: str, request: Request) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return _etag_json(_cached_project_snapshot(
            context.state_dir,
            slice_name="observability",
            cfg=context.config,
            root=context.project_root,
            token=_web_session_cookie(request),
        ), request)

    @app.get("/api/projects/{project_id}/web/perf/summary")
    def project_web_perf_summary(project_id: str, limit: int = 2000) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        summary_state_dir = context.state_dir if timing_log_path(context.state_dir).exists() else state_dir
        return JSONResponse(summarize_timings(
            summary_state_dir,
            project_id="" if summary_state_dir == context.state_dir else project_id,
            limit=limit,
        ))

    @app.get("/api/projects/{project_id}/health/summary")
    def project_health_summary(project_id: str) -> JSONResponse:
        """Cheap canonical header source (doc116 §11.1): runtime truth, one
        task-count authority (active kanban set), projection freshness.
        Never touches snapshot aggregation."""
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        sd = context.state_dir
        runtime_state = _project_runtime_state(sd, config=context.config)
        counts: dict[str, int] = {}
        queued = 0
        try:
            from zf.core.task.kanban_projection import _is_fanout_queue_wait
            from zf.core.task.store import TaskStore as _TaskStore

            for task in _TaskStore(sd / "kanban.json").list_all():
                status = str(getattr(task, "status", "") or "unknown")
                counts[status] = counts.get(status, 0) + 1
                # Board 把 fanout 排队(等 lane 空位)投影到 Todo 列(7c0ec4c7,
                # 刻意:排队≠被问题挡住);header 若按 raw status 数 blocked,
                # 就会出现"列里没有 Blocked、header 却报 N blocked"的口径打架。
                # 与 Board 同一判据拆分:queued 单列,blocked 只剩真阻塞。
                if status == "blocked" and _is_fanout_queue_wait(task):
                    queued += 1
        except Exception:
            counts = {}
            queued = 0
        events_path = sd / "events.jsonl"
        last_event_age_s: float | None = None
        seq = _event_global_seq(sd)
        if events_path.exists():
            try:
                import time as _time

                last_event_age_s = round(_time.time() - events_path.stat().st_mtime, 1)
            except OSError:
                pass
        try:
            from zf.web.projections import read_model

            proj = read_model.projection_status(sd)
            projection = {
                "state": proj.get("projection_state"),
                "lag": proj.get("projection_lag"),
                "tail_behind": proj.get("tail_behind"),
            }
        except Exception:
            projection = {}
        active = sum(v for k, v in counts.items() if k in ("in_progress", "review", "verify"))
        blocked = max(0, counts.get("blocked", 0) - queued)
        return JSONResponse({
            "schema_version": "project-health.v1",
            "runtime_state": runtime_state,
            "live": runtime_state == "running",
            "seq": seq,
            "last_event_age_s": last_event_age_s,
            "task_counts": counts,
            "active": active,
            "queued": queued,
            "blocked": blocked,
            "projection": projection,
        })

    @app.get("/api/projects/{project_id}/snapshot/light")
    def project_snapshot_light(project_id: str, request: Request) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return _etag_json(_cached_project_snapshot(
            context.state_dir,
            slice_name="light",
            cfg=context.config,
            root=context.project_root,
            token=_web_session_cookie(request),
        ), request)

    @app.get("/api/projects/{project_id}/board-tasks")
    def project_board_tasks(project_id: str, work_items: bool = False) -> JSONResponse:
        from zf.web.board_bootstrap import board_tasks, BoardTasksChanged
        context = _resolve_api_project(project_id, default_project_id=default_project_id,
            default_state_dir=state_dir, default_config=config, default_project_root=project_root)
        try:
            return JSONResponse(board_tasks(context.state_dir, project_id=project_id, work_items=work_items),
                                headers={"Cache-Control": "no-store"})
        except (BoardTasksChanged, OSError, ValueError):
            return JSONResponse({"status": "unavailable"}, status_code=503,
                                headers={"Retry-After": "1", "Cache-Control": "no-store"})

    @app.get("/api/projects/{project_id}/snapshot/board")
    def project_snapshot_board(project_id: str, request: Request) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        board = board_snapshot_summary(_cached_project_snapshot(
            context.state_dir, slice_name="board", cfg=context.config, root=context.project_root,
            token=_web_session_cookie(request),
        ))
        if request.headers.get("x-zf-view") == "v1":
            return page_response(request, context.state_dir, "board", board)
        return _etag_json(board, request)

    @app.get("/api/projects/{project_id}/board-cards")
    def project_board_cards(project_id: str) -> JSONResponse:
        from zf.web.dashboard_projection import read_dashboard
        from zf.web.projection_jobs import build_job
        from zf.web.projection_worker import ProjectionJob

        context = _resolve_api_project(project_id, default_project_id=default_project_id,
            default_state_dir=state_dir, default_config=config, default_project_root=project_root)
        job = ProjectionJob(context.state_dir, context.project_root, "board-cards", context.config, project_id)
        data = read_dashboard(context.state_dir, context.project_root, context.config, job.group,
                              lambda: build_job(job), worker=active_worker(app), project_id=project_id)
        summary = board_snapshot_summary(data)
        return JSONResponse({"schema_version": "board-cards.v1", "project_id": project_id,
            "source": "projection", "tasks": summary["tasks"], "archive_tasks": summary["archive_tasks"],
            "read_projection": data["read_projection"]}, headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{project_id}/snapshot/runtime")
    def project_snapshot_runtime(project_id: str, request: Request) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_snapshot_slice(
            context.state_dir,
            slice_name="runtime",
            config=context.config,
            project_root=context.project_root,
            web_session_token=_web_session_cookie(request),
        ))

    @app.get("/api/projects/{project_id}/snapshot/observability")
    def project_snapshot_observability(project_id: str, request: Request) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return _etag_json(_cached_project_snapshot(
            context.state_dir,
            slice_name="observability-summary",
            cfg=context.config, root=context.project_root,
            token=_web_session_cookie(request),
        ), request)

    @app.get("/api/projects/{project_id}/delivery-features")
    def project_delivery_features(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        from zf.web.projections.projection_failures import collect_projection_failures
        with collect_projection_failures() as failures:
            delivery_rows = _safe_snapshot_projection(
                "delivery_features", [], lambda: _delivery_features(context.state_dir, config=context.config)
            )
            features = _safe_snapshot_projection(
                "features", [], lambda: _features(context.state_dir, delivery_features=delivery_rows)
            )
        if failures:
            return JSONResponse({"status": "unavailable"}, status_code=503,
                                headers={"Retry-After": "1", "Cache-Control": "no-store"})
        return JSONResponse({"delivery_features": delivery_rows, "features": features})

    @app.get("/api/projects/{project_id}/kanban-agent/summary")
    def project_kanban_agent_summary_api(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(project_kanban_agent_summary(
            context.state_dir,
            config=context.config,
            project_root=context.project_root,
            project_id=project_id,
        ))

    @app.get("/api/projects/{project_id}/kanban-agent/capabilities")
    def project_chat_capabilities(project_id: str) -> JSONResponse:
        context = resolve_chat_project(project_id)
        return JSONResponse({
            "project_id": project_id,
            "allowed": sorted(_ALLOWED_WEB_ACTIONS),
            "agent_surface": _project_chat_surface(context.config),
        }, headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{project_id}/kanban-agent/pending-proposals")
    def project_kanban_pending_proposals(project_id: str) -> JSONResponse:
        # chat-e2e F2: proposals must survive the originating browser session.
        from zf.runtime.kanban_proposals import pending_kanban_proposals

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        try:
            events = event_log_from_project(context.state_dir, config=context.config).read_all_readonly()
        except Exception as exc:
            raise HTTPException(503, "pending proposals unavailable") from exc
        return JSONResponse({
            "schema_version": "kanban-agent.pending-proposals.v1",
            "project_id": project_id,
            "items": pending_kanban_proposals(events),
        })

    @app.get("/api/projects/{project_id}/tasks/{task_id}/record")
    def project_task_reading_record(project_id: str, task_id: str) -> JSONResponse:
        from zf.web.board_bootstrap import task_reading_record
        context = _resolve_api_project(
            project_id, default_project_id=default_project_id, default_state_dir=state_dir,
            default_config=config, default_project_root=project_root,
        )
        record = task_reading_record(context.state_dir, task_id)
        if record is None:
            raise HTTPException(404, f"task {task_id!r} not found")
        return JSONResponse(record)

    @app.get("/api/projects/{project_id}/tasks/{task_id}")
    def project_task_detail(project_id: str, task_id: str, request: Request) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        detail = _task_detail(
            context.state_dir,
            task_id,
            config=context.config,
            project_root=context.project_root,
        )
        if detail is None:
            raise HTTPException(404, f"task {task_id!r} not found")
        return page_response(request, context.state_dir, "task", detail)

    @app.get("/api/projects/{project_id}/tasks/{task_id}/timeline")
    def project_task_timeline(
        project_id: str,
        task_id: str,
        limit: int = 200,
        deep: bool = False,
    ) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        timeline = _task_timeline(
            context.state_dir,
            task_id,
            config=context.config,
            limit=limit,
            deep=deep,
        )
        if timeline is None:
            raise HTTPException(404, f"task {task_id!r} not found")
        return JSONResponse(timeline)

    @app.get("/api/projects/{project_id}/tasks/{task_id}/diff")
    def project_task_diff(project_id: str, task_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_task_diff(
            context.state_dir,
            task_id,
            config=context.config,
            project_root=context.project_root,
        ))

    @app.get("/api/projects/{project_id}/agents")
    def project_agents(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_agents(
            context.state_dir,
            config=context.config,
            project_root=context.project_root,
        ))

    @app.get("/api/projects/{project_id}/roles")
    def project_roles(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_roles(context.state_dir, config=context.config))

    @app.get("/api/projects/{project_id}/workdirs")
    def project_workdirs(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_workdirs(
            context.state_dir,
            config=context.config,
            project_root=context.project_root,
        ))

    @app.get("/api/projects/{project_id}/integration-queue")
    def project_integration_queue(project_id: str) -> JSONResponse:
        from zf.runtime.integration_queue import read_integration_queue

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(read_integration_queue(
            context.state_dir,
            project_root=context.project_root,
        ))

    @app.get("/api/projects/{project_id}/repair-actions")
    def project_repair_actions(project_id: str) -> JSONResponse:
        from zf.runtime.repair_actions import read_repair_actions

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(read_repair_actions(context.state_dir))

    @app.get("/api/projects/{project_id}/runtime")
    def project_runtime(project_id: str, request: Request) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_runtime(
            context.state_dir,
            config=context.config,
            project_root=context.project_root,
            web_session_token=_web_session_cookie(request),
        ))

    @app.get("/api/projects/{project_id}/run-manager")
    def project_run_manager(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        from zf.runtime.run_manager import build_run_manager_projection

        return JSONResponse(build_run_manager_projection(
            context.state_dir,
            config=context.config,
            project_root=context.project_root,
        ))

    @app.get("/api/projects/{project_id}/run-contract")
    def project_run_contract(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        from zf.runtime.delivery_projection import project_run_contract

        return JSONResponse(project_run_contract(context.state_dir))

    @app.get("/api/projects/{project_id}/failure-candidates")
    def project_failure_candidates(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        from zf.runtime.delivery_projection import project_failure_candidates

        return JSONResponse(project_failure_candidates(context.state_dir))

    @app.get("/api/projects/{project_id}/real-e2e-matrix")
    def project_real_e2e_matrix(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        from zf.runtime.delivery_projection import project_real_e2e_matrix

        return JSONResponse(project_real_e2e_matrix(
            context.state_dir,
            project_root=context.project_root,
        ))

    @app.get("/api/projects/{project_id}/run-goal")
    def project_run_goal(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        from zf.runtime.run_manager import build_run_goal_projection

        return JSONResponse(build_run_goal_projection(
            EventLog(context.state_dir / "events.jsonl").read_all(),
        ))

    @app.get("/api/projects/{project_id}/workflow/graph")
    def project_workflow_graph(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_workflow_graph(context.state_dir, config=context.config))

    @app.get("/api/projects/{project_id}/config/render")
    def project_config_render(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        if context.config is None:
            raise HTTPException(404, f"project {project_id!r} has no loaded zf.yaml")
        from zf.core.config.render import build_config_inspection_report

        return JSONResponse(build_config_inspection_report(
            context.config,
            config_path=context.config_path,
            project_root=context.project_root,
            state_dir=context.state_dir,
        ))

    @app.get("/api/projects/{project_id}/regression-cases")
    def project_regression_cases(project_id: str, feature_id: str = "") -> JSONResponse:
        # design 101 §8 C — list captured deterministic regression cases.
        from dataclasses import asdict as _asdict

        from zf.runtime.regression_case import list_regression_cases

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        cases = list_regression_cases(context.state_dir)
        if feature_id:
            cases = [c for c in cases if not c.feature_id or c.feature_id == feature_id]
        return JSONResponse({"cases": [_asdict(c) for c in cases]})

    @app.get("/api/projects/{project_id}/events")
    def project_events(
        project_id: str,
        limit: int = 100,
        cursor: int | None = None,
        task_id: str | None = None,
        actor: str | None = None,
        type: str | None = None,  # noqa: A002
        prefix: str | None = None,
        failed: bool = False,
        blocked: bool = False,
        require_fresh: bool = False,
    ) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_events_page(
            context.state_dir,
            limit=limit,
            cursor=cursor,
            task_id=task_id,
            actor=actor,
            event_type=type,
            event_prefix=prefix,
            failed=failed,
            blocked=blocked,
            config=context.config,
            require_fresh=require_fresh,
        ))

    @app.get("/api/projects/{project_id}/events/{event_id}")
    def project_event_detail(project_id: str, event_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_event_detail_payload(
            context.state_dir,
            event_id,
            config=context.config,
        ))

    @app.get("/api/projects/{project_id}/agent-session/history")
    def project_agent_session_history(
        project_id: str,
        surface: str = "kanban_agent",
        thread_id: str = "",
        conversation_id: str = "",
        backend: str = "",
        task_id: str = "",
        limit: int = 160,
        before_seq: int | None = None,
        require_fresh: bool = False,
    ) -> JSONResponse:
        from zf.web.projections import read_model

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        page = read_model.agent_session_history(
            context.state_dir,
            surface=surface,
            thread_id=thread_id,
            conversation_id=conversation_id,
            backend=backend,
            task_id=task_id,
            project_id=project_id,
            limit=limit,
            before_seq=before_seq,
            config=context.config,
            require_fresh=require_fresh,
        )
        if page is None:
            raise HTTPException(404, f"agent session history surface {surface!r} not found")
        return JSONResponse(page)

    @app.get("/api/projects/{project_id}/agent-session/raw-output")
    def project_agent_session_raw_output(
        project_id: str,
        ref: str,
        offset: int = 0,
        limit: int = 524288,
    ) -> JSONResponse:
        from zf.runtime.agent_session_output import read_agent_output_artifact

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        try:
            payload = read_agent_output_artifact(
                context.state_dir,
                ref,
                offset=offset,
                limit=limit,
            )
        except FileNotFoundError:
            raise HTTPException(404, f"raw output artifact {ref!r} not found") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return JSONResponse(payload)

    @app.get("/api/projects/{project_id}/diagnostics/logs")
    def project_diagnostics_logs(
        project_id: str,
        limit: int = 200,
        level: str = "INFO",
        task_id: str | None = None,
        role: str | None = None,
        trace_id: str | None = None,
    ) -> JSONResponse:
        from zf.runtime.log_projection import build_log_rows

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        rows = build_log_rows(
            _events_with_seq(context.state_dir, config=context.config),
            limit=max(1, min(limit, 500)),
            level_min=level,
            task_id=task_id or "",
            role=role or "",
            trace_id=trace_id or "",
        )
        return JSONResponse({
            "schema_version": "diagnostics-logs.v1",
            "project_id": project_id,
            "rows": rows,
            "count": len(rows),
        })

    @app.get("/api/projects/{project_id}/channels")
    def project_channels(
        project_id: str,
        require_fresh: bool = False,
    ) -> JSONResponse:
        from zf.runtime.channel_projection import project_channels as _project_channels
        from zf.web.projections import read_model

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        try:
            projected = read_model.channel_summary(
                context.state_dir,
                config=context.config,
                require_fresh=require_fresh,
            )
            if projected is not None:
                return JSONResponse(projected)
        except Exception:
            pass
        return JSONResponse(_project_channels(context.state_dir))

    @app.get("/api/projects/{project_id}/channels/{channel_id}")
    def project_channel_detail(project_id: str, channel_id: str) -> JSONResponse:
        from zf.runtime.channel_projection import (
            DEFAULT_CHANNEL_IDS,
            project_channel,
            project_empty_channel,
        )

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        detail = project_channel(context.state_dir, channel_id)
        if detail is None:
            if channel_id.strip().lower() in DEFAULT_CHANNEL_IDS:
                return JSONResponse(project_empty_channel(channel_id))
            raise HTTPException(404, f"channel {channel_id!r} not found")
        return JSONResponse(detail)

    @app.get("/api/projects/{project_id}/channels/{channel_id}/conversation")
    def project_channel_conversation_page(
        project_id: str,
        channel_id: str,
        limit: int = 50,
        before: str = "",
    ) -> JSONResponse:
        from zf.runtime.channel_conversation_projection import empty_channel_conversation
        from zf.runtime.channel_projection import DEFAULT_CHANNEL_IDS
        from zf.web.channel_conversation_route import build_channel_conversation_page

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        conversation = build_channel_conversation_page(
            context.state_dir,
            channel_id,
            config=context.config,
            limit=limit,
            before=before,
        )
        if conversation is None:
            if channel_id.strip().lower() in DEFAULT_CHANNEL_IDS:
                return JSONResponse(empty_channel_conversation(channel_id))
            raise HTTPException(404, f"channel {channel_id!r} not found")
        return JSONResponse(conversation)

    @app.get("/api/projects/{project_id}/channels/{channel_id}/history/search")
    def project_channel_history_search(
        project_id: str,
        channel_id: str,
        q: str = "",
        thread_id: str = "",
        member_id: str = "",
        mention: str = "",
        limit: int = 50,
    ) -> JSONResponse:
        from zf.runtime.channel_projection import search_channel_history

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(search_channel_history(
            context.state_dir,
            channel_id,
            q=q,
            thread_id=thread_id,
            member_id=member_id,
            mention=mention,
            limit=limit,
        ))

    @app.get("/api/projects/{project_id}/candidates/{pdd_id}")
    def project_candidate_detail(project_id: str, pdd_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_candidate_detail(context.state_dir, pdd_id, config=context.config))

    @app.get("/api/projects/{project_id}/fanouts/{fanout_id}")
    def project_fanout_detail(project_id: str, fanout_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_fanout_detail(context.state_dir, fanout_id, config=context.config))

    @app.get("/api/projects/{project_id}/runs/{run_id}")
    def project_run_detail(project_id: str, run_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_run_detail(context.state_dir, run_id, config=context.config))

    @app.get("/api/projects/{project_id}/runs/{run_id}/dossier")
    def project_run_dossier(
        project_id: str,
        run_id: str,
        section: str = "",
        preview: bool = False,
    ) -> JSONResponse:
        from zf.runtime.goal_dossier import (
            GoalDossierError,
            build_cached_goal_dossier,
            goal_dossier_view,
        )

        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        try:
            dossier = build_cached_goal_dossier(
                context.state_dir,
                run_id,
                project_root=context.project_root,
                config=context.config,
            )
            return JSONResponse(goal_dossier_view(
                dossier,
                section=section,
                preview=preview,
            ))
        except GoalDossierError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/projects/{project_id}/search")
    def project_search(project_id: str, q: str = "", limit: int = 50) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_search(
            context.state_dir,
            q=q,
            limit=limit,
            config=context.config,
        ))

    @app.get("/api/projects/{project_id}/automations")
    def project_automation_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        from zf.web.projections.events import events_read_days as _erd

        return JSONResponse(project_automations(
            context.state_dir,
            events=_erd(context.state_dir, 14, config=context.config),
            project_id=project_id,
            project_name=(
                context.config.project.name
                if context.config is not None else context.project_root.name
            ),
        ))

    @app.get("/api/projects/{project_id}/agent-monitoring")
    def project_agent_monitoring_page(project_id: str) -> JSONResponse:
        import sqlite3
        from zf.web.agent_monitoring import read_agent_monitoring, MonitoringSourceChanged
        context = _resolve_api_project(
            project_id, default_project_id=default_project_id,
            default_state_dir=state_dir, default_config=config,
            default_project_root=project_root,
        )
        try:
            return JSONResponse(read_agent_monitoring(
                context.state_dir, project_id=project_id, config=context.config,
                project_root=context.project_root, worker=active_worker(app),
            ))
        except (MonitoringSourceChanged, OSError, sqlite3.DatabaseError):
            return JSONResponse({"status": "refreshing", "detail": "Monitoring sources unavailable or changed; retry"},
                                status_code=503, headers={"Retry-After": "1"})

    @app.get("/api/projects/{project_id}/agent-live")
    def project_agent_live_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        from zf.web.projections.events import events_read_days as _erd

        return JSONResponse(project_agent_live(context.state_dir, events=_erd(context.state_dir, 7, config=context.config)))

    @app.get("/api/projects/{project_id}/agent-cockpit")
    def project_agent_cockpit_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        agents = _agents(
            context.state_dir,
            config=context.config,
            project_root=context.project_root,
        )
        from zf.web.projections.events import events_read_days as _erd

        return JSONResponse(project_agent_cockpit(context.state_dir, events=_erd(context.state_dir, 7, config=context.config), agents=agents))

    @app.get("/api/projects/{project_id}/assignment-routes")
    def project_assignment_routes_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(project_assignment_routes(context.state_dir))

    @app.get("/api/projects/{project_id}/recovery")
    def project_recovery_catalog_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(project_recovery_catalog(context.state_dir))

    @app.get("/api/projects/{project_id}/pause-lifecycle")
    def project_pause_lifecycle_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(project_pause_lifecycle(context.state_dir))

    @app.get("/api/projects/{project_id}/gate-projection")
    def project_gate_projection_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        configured_backend = _canonical_operator_backend(
            os.environ.get("ZF_KANBAN_AGENT_BACKEND", "")
            or getattr(getattr(context.config, "orchestrator", None), "backend", "")
        )
        event_log = event_log_from_project(context.state_dir, config=context.config)
        return JSONResponse(project_gate_projection(
            context.state_dir,
            config=context.config,
            project_root=context.project_root,
            operator_backends=_operator_backend_options(
                configured_backend=configured_backend,
            ),
            allowed_actions=KANBAN_AGENT_ALLOWED_ACTIONS,
            web_token_configured=_web_action_token_configured(),
            web_authorization_available=_web_action_authorization_available(),
            web_mutation_mode=_web_mutation_mode(),
            events=event_log.read_all(),
        ))

    @app.get("/api/projects/{project_id}/hook-registry")
    def project_hook_registry_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        event_log = event_log_from_project(context.state_dir, config=context.config)
        return JSONResponse(project_hook_registry(
            context.state_dir,
            config=context.config,
            project_root=context.project_root,
            events=event_log.read_all(),
        ))

    @app.get("/api/projects/{project_id}/provider-capabilities")
    def project_provider_capabilities_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        configured_backend = _canonical_operator_backend(
            os.environ.get("ZF_KANBAN_AGENT_BACKEND", "")
            or getattr(getattr(context.config, "orchestrator", None), "backend", "")
        )
        return JSONResponse(project_provider_capabilities(
            config=context.config,
            operator_backends=_operator_backend_options(
                configured_backend=configured_backend,
            ),
        ))

    @app.get("/api/projects/{project_id}/spine-review")
    def project_spine_review_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(project_spine_review_insight(
            context.state_dir,
            project_id=project_id,
        ))

    @app.get("/api/projects/{project_id}/workflow-spine")
    def project_workflow_spine_page(project_id: str) -> JSONResponse:
        """131-P0-5:shadow spine 四投影的只读解释(WebKanban health/explain)。"""
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(read_spine_explain(context.state_dir))

    @app.get("/api/projects/{project_id}/mutation-audit")
    def project_mutation_audit_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(project_mutation_audit(context.state_dir))

    @app.get("/api/projects/{project_id}/worktree-drift")
    def project_worktree_drift_page(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(project_worktree_drift_audit(context.state_dir))

    @app.get("/api/projects/{project_id}/operator/session")
    def project_operator_session(project_id: str) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return JSONResponse(_operator_session_status(
            context.state_dir,
            project_root=context.project_root,
        ))

    @app.get("/api/projects/{project_id}/operator/output")
    def project_operator_output(
        project_id: str,
        cursor: int = 0,
        limit: int = 200,
    ) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        manager = _operator_session_manager(
            context.state_dir,
            project_root=context.project_root,
        )
        return JSONResponse(redact_obj(
            manager.output_since(cursor=max(cursor, 0), limit=limit),
        ))

    @app.get("/api/projects/{project_id}/operator/stream")
    async def project_operator_stream(
        project_id: str,
        request: Request,
        cursor: int = 0,
    ) -> StreamingResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        return StreamingResponse(
            _tail_operator_output(
                context.state_dir,
                project_root=context.project_root,
                request=request,
                cursor=max(cursor, 0),
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/projects/{project_id}/operator/start")
    async def project_operator_start(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
        x_idempotency_key: str | None = Header(default=None),
    ) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        payload = await _request_json(request)
        payload["project_id"] = project_id
        result = _web_action(
            context.state_dir,
            "start-operator-session",
            payload=payload,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            x_idempotency_key=x_idempotency_key,
            config=context.config,
            project_root=context.project_root,
            project_id=project_id,
            legacy_route=False,
        )
        status_code = int(result.pop("_status_code", 200))
        return JSONResponse(result, status_code=status_code)

    @app.post("/api/projects/{project_id}/operator/input")
    async def project_operator_input(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        auth_error = _web_mutation_auth_error(
            "operator-input",
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
        )
        if auth_error:
            status_code = int(auth_error.pop("_status_code", 403))
            return JSONResponse(auth_error, status_code=status_code)
        payload = await _request_json(request)
        text = str(payload.get("text") or "")
        if not text.strip():
            return JSONResponse(
                {"ok": False, "status": "invalid_payload", "reason": "text is required"},
                status_code=422,
            )
        return JSONResponse(_operator_input(
            context.state_dir,
            project_root=context.project_root,
            project_id=project_id,
            text=text,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            config=context.config,
        ))

    @app.post("/api/projects/{project_id}/operator/stop")
    async def project_operator_stop(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        auth_error = _web_mutation_auth_error(
            "operator-stop",
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
        )
        if auth_error:
            status_code = int(auth_error.pop("_status_code", 403))
            return JSONResponse(auth_error, status_code=status_code)
        payload = await _request_json(request)
        reason = str(payload.get("reason") or "web stop requested")
        return JSONResponse(_operator_stop(
            context.state_dir,
            project_root=context.project_root,
            reason=reason,
        ))

    @app.get("/api/projects/{project_id}/stream")
    async def project_stream(project_id: str, request: Request) -> StreamingResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        cursor = _parse_cursor(request.query_params.get("cursor"))
        return StreamingResponse(
            _tail_events(
                context.state_dir,
                request,
                event_log=event_log_from_project(
                    context.state_dir,
                    config=context.config,
                ),
                cursor=cursor,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.websocket("/api/projects/{project_id}/operator/io")
    async def project_operator_io(project_id: str, websocket: WebSocket) -> None:
        try:
            context = _resolve_api_project(
                project_id,
                default_project_id=default_project_id,
                default_state_dir=state_dir,
                default_config=config,
                default_project_root=project_root,
            )
        except HTTPException:
            await websocket.close(code=1008)
            return
        await _operator_io_socket(
            websocket,
            state_dir=context.state_dir,
            project_root=context.project_root,
        )

    @app.websocket("/api/projects/{project_id}/operator/control")
    async def project_operator_control(project_id: str, websocket: WebSocket) -> None:
        try:
            context = _resolve_api_project(
                project_id,
                default_project_id=default_project_id,
                default_state_dir=state_dir,
                default_config=config,
                default_project_root=project_root,
            )
        except HTTPException:
            await websocket.close(code=1008)
            return
        await _operator_control_socket(
            websocket,
            state_dir=context.state_dir,
            project_root=context.project_root,
        )

    @app.post("/api/projects/{project_id}/actions/{action_name}")
    async def project_action(
        project_id: str,
        action_name: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
        x_idempotency_key: str | None = Header(default=None),
    ) -> JSONResponse:
        context = _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )
        raw_payload = await _request_json(request)
        envelope = _project_action_envelope(
            project_id,
            raw_payload,
            canonical_project_id=str(
                getattr(getattr(context.config, "project", None), "name", "")
                or ""
            ),
        )
        if not envelope["ok"]:
            return JSONResponse(envelope, status_code=int(envelope["_status_code"]))
        if request.headers.get("x-zf-receipt-id"):
            from zf.web.main_bot_receipts import bind_action_receipt

            denied = await asyncio.to_thread(
                bind_action_receipt, request, context.state_dir, project_id, action_name, envelope,
                x_idempotency_key, _web_mutation_auth_error, _web_session_cookie(request),
            )
            if denied is not None:
                return denied
        # OBS-A5-1: _web_action runs the action synchronously — for a sync:true
        # turn that is the whole headless run (observed 525s), which would block
        # the uvicorn event loop and freeze every other GET/SSE for its duration.
        # Offload to a worker thread so the loop stays responsive. Real UI actions
        # already return fast (async 202 background thread); this covers the
        # sync:true script path.
        result = await asyncio.to_thread(
            _web_action,
            context.state_dir,
            action_name,
            payload=envelope["payload"],
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            x_idempotency_key=x_idempotency_key or envelope.get("idempotency_key"),
            config=context.config,
            project_root=context.project_root,
            project_id=project_id,
            legacy_route=False,
            source_session_id=str(raw_payload.get("source_session_id") or ""),
        )
        status_code = int(result.pop("_status_code", 200))
        headers = {"Cache-Control": "no-store"} if action_name == "provider-verification-link" else None
        return JSONResponse(result, status_code=status_code, headers=headers)

    @app.get("/api/provider-health")
    def provider_health() -> JSONResponse:
        from zf.runtime.provider_health import project_provider_health

        return JSONResponse(project_provider_health(state_dir))

    @app.get("/api/stage-reports/latest")
    def latest_stage_report() -> JSONResponse:
        if not default_project_id:
            return JSONResponse(_no_default_project_payload(), status_code=409)
        from zf.runtime.stage_reports import read_latest_stage_report

        return JSONResponse(read_latest_stage_report(state_dir))

    @app.get("/api/autoresearch")
    def autoresearch_projection() -> JSONResponse:
        return JSONResponse(project_autoresearch_state(
            state_dir,
            project_root=project_root,
        ))

    @app.get("/api/repair-actions")
    def repair_actions_projection() -> JSONResponse:
        from zf.runtime.repair_actions import read_repair_actions

        return JSONResponse(read_repair_actions(state_dir))

    @app.get("/api/tasks/{task_id}/diff")
    def task_diff(task_id: str) -> JSONResponse:
        return JSONResponse(_task_diff(
            state_dir,
            task_id,
            config=config,
            project_root=project_root,
        ))

    @app.get("/api/tasks/{task_id}/timeline")
    def task_timeline(
        task_id: str,
        limit: int = 200,
        deep: bool = False,
    ) -> JSONResponse:
        timeline = _task_timeline(
            state_dir,
            task_id,
            config=config,
            limit=limit,
            deep=deep,
        )
        if timeline is None:
            raise HTTPException(404, f"task {task_id!r} not found")
        return JSONResponse(timeline)

    @app.get("/api/tasks/{task_id}/runs")
    def task_runs(task_id: str) -> JSONResponse:
        return JSONResponse(_task_runs(state_dir, project_root=project_root, task_id=task_id))

    @app.get("/api/tasks/{task_id}/why-not-done")
    def task_why_not_done(task_id: str) -> JSONResponse:
        from zf.runtime.long_horizon import project_why_not_done

        return JSONResponse(project_why_not_done(
            state_dir,
            task_id,
            config=config,
            project_root=project_root,
        ).to_dict())

    @app.get("/api/tasks/{task_id}/resume-packet")
    def task_resume_packet(task_id: str, dispatch_id: str = "") -> JSONResponse:
        from zf.runtime.long_horizon import build_resume_packet

        return JSONResponse(build_resume_packet(
            state_dir,
            task_id,
            dispatch_id=dispatch_id,
            config=config,
            project_root=project_root,
        ))

    @app.get("/api/tasks/{task_id}/workpad")
    def task_workpad(task_id: str) -> JSONResponse:
        from zf.runtime.long_horizon import project_workpad

        return JSONResponse(project_workpad(
            state_dir,
            task_id,
            config=config,
            project_root=project_root,
        ).to_dict())

    @app.get("/api/tasks/{task_id}/retry-metadata")
    def task_retry_metadata(task_id: str) -> JSONResponse:
        from zf.runtime.long_horizon import project_retry_metadata

        return JSONResponse(project_retry_metadata(state_dir, task_id).to_dict())

    @app.get("/api/tasks/{task_id}/decision-trace")
    def task_decision_trace(task_id: str) -> JSONResponse:
        from zf.runtime.long_horizon import decision_trace_for_task

        return JSONResponse(decision_trace_for_task(state_dir, task_id))

    @app.get("/api/tasks/{task_id}/progress-projection")
    def task_progress_projection(task_id: str) -> JSONResponse:
        from zf.runtime.progress_projection import project_task_progress

        return JSONResponse(project_task_progress(state_dir, task_id))

    @app.get("/api/tasks/{task_id}/operations")
    def task_operations(task_id: str) -> JSONResponse:
        from zf.web.projections.operations import task_operations as project_task_operations

        return JSONResponse(project_task_operations(state_dir, task_id, config=config))

    @app.get("/api/tasks/{task_id}/harness-score")
    def task_harness_score(task_id: str) -> JSONResponse:
        from zf.runtime.long_horizon import (
            audit_completion,
            harness_strength_score,
            project_why_not_done,
        )

        projection = project_why_not_done(
            state_dir,
            task_id,
            config=config,
            project_root=project_root,
        )
        audit = audit_completion(
            state_dir,
            task_id,
            config=config,
            project_root=project_root,
        )
        return JSONResponse(harness_strength_score(
            why_not_done=projection,
            completion_audit=audit,
        ))

    @app.get("/api/tasks/{task_id}/skills-projection")
    def task_skills_projection(task_id: str) -> JSONResponse:
        from zf.runtime.long_horizon import project_skill_set

        return JSONResponse(project_skill_set(
            state_dir,
            task_id,
            config=config,
        ))

    @app.get("/api/tasks/{task_id}")
    def task_detail(task_id: str) -> JSONResponse:
        detail = _task_detail(
            state_dir,
            task_id,
            config=config,
            project_root=project_root,
        )
        if detail is None:
            raise HTTPException(404, f"task {task_id!r} not found")
        return JSONResponse(detail)

    @app.get("/api/traces/{trace_id}")
    def trace_detail(trace_id: str) -> JSONResponse:
        return JSONResponse(_trace_detail(state_dir, trace_id, config=config))

    @app.get("/api/operations/{dispatch_id}")
    def operation_detail(dispatch_id: str) -> JSONResponse:
        from zf.web.projections.operations import dispatch_operation

        return JSONResponse(dispatch_operation(state_dir, dispatch_id, config=config))

    @app.get("/api/workflow-operations/{operation_id}")
    def workflow_operation_detail(operation_id: str) -> JSONResponse:
        from zf.web.projections.operations import workflow_operation

        return JSONResponse(workflow_operation(state_dir, operation_id, config=config))

    @app.get("/api/candidates/{pdd_id}")
    def candidate_detail(pdd_id: str) -> JSONResponse:
        return JSONResponse(_candidate_detail(state_dir, pdd_id, config=config))

    @app.get("/api/fanouts/{fanout_id}")
    def fanout_detail(fanout_id: str) -> JSONResponse:
        return JSONResponse(_fanout_detail(state_dir, fanout_id, config=config))

    @app.get("/api/fanout-identities")
    def fanout_identities() -> JSONResponse:
        from zf.runtime.fanout_identity import read_fanout_identities

        return JSONResponse(read_fanout_identities(state_dir))

    @app.get("/api/integrations/{feature_id}")
    def integration_item(feature_id: str) -> JSONResponse:
        from zf.runtime.long_horizon import build_integration_item

        return JSONResponse(build_integration_item(
            state_dir,
            feature_id,
            project_root=project_root,
        ).to_dict())

    @app.get("/api/integration-queue")
    def integration_queue() -> JSONResponse:
        from zf.runtime.integration_queue import read_integration_queue

        return JSONResponse(read_integration_queue(
            state_dir,
            project_root=project_root,
        ))

    @app.get("/api/goals/{feature_id}")
    def goal_projection(feature_id: str) -> JSONResponse:
        from zf.runtime.long_horizon import map_goal_to_work_units

        return JSONResponse(map_goal_to_work_units(
            state_dir,
            feature_id,
            config=config,
        ))

    @app.get("/api/archives/tasks")
    def archive_tasks(include_active: bool = False) -> JSONResponse:
        return JSONResponse(_archive_tasks(state_dir, include_active=include_active, config=config))

    @app.get("/api/runs")
    def runs() -> JSONResponse:
        return JSONResponse(_runs_index(state_dir, project_root=project_root))

    @app.get("/api/runs/active")
    def active_runs() -> JSONResponse:
        return JSONResponse(_active_runs(state_dir, project_root=project_root))

    @app.get("/api/runs/{run_id}/events")
    def run_events(run_id: str) -> JSONResponse:
        return JSONResponse(_run_events(state_dir, run_id))

    @app.get("/api/runs/{run_id}/scorecard")
    def run_scorecard(run_id: str) -> JSONResponse:
        return JSONResponse(_run_scorecard(state_dir, run_id))

    @app.get("/api/runs/{run_id}/fanouts")
    def run_fanouts(run_id: str) -> JSONResponse:
        return JSONResponse(_run_fanouts(state_dir, run_id))

    @app.get("/api/runs/{run_id}/dossier")
    def run_dossier(
        run_id: str,
        section: str = "",
        preview: bool = False,
    ) -> JSONResponse:
        from zf.runtime.goal_dossier import (
            GoalDossierError,
            build_cached_goal_dossier,
            goal_dossier_view,
        )

        try:
            dossier = build_cached_goal_dossier(
                state_dir,
                run_id,
                project_root=project_root,
                config=config,
            )
            return JSONResponse(goal_dossier_view(
                dossier,
                section=section,
                preview=preview,
            ))
        except GoalDossierError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/runs/{run_id}")
    def run_detail(run_id: str) -> JSONResponse:
        return JSONResponse(_run_detail(state_dir, run_id, config=config))

    @app.get("/api/workdirs")
    def workdirs() -> JSONResponse:
        return JSONResponse(_workdirs(
            state_dir,
            config=config,
            project_root=project_root,
        ))

    @app.get("/api/workdirs/snapshots")
    def workdirs_snapshots() -> JSONResponse:
        return JSONResponse(project_reader_snapshots(state_dir, config=config, project_root=project_root))

    @app.get("/api/agents")
    def agents() -> JSONResponse:
        return JSONResponse(_agents(state_dir, config=config, project_root=project_root))

    @app.get("/api/roles")
    def roles() -> JSONResponse:
        return JSONResponse(_roles(state_dir, config=config))

    @app.get("/api/runtime")
    def runtime(request: Request) -> JSONResponse:
        return JSONResponse(_runtime(
            state_dir,
            config=config,
            project_root=project_root,
            web_session_token=_web_session_cookie(request),
        ))

    @app.get("/api/gate-projection")
    def gate_projection() -> JSONResponse:
        configured_backend = _canonical_operator_backend(
            os.environ.get("ZF_KANBAN_AGENT_BACKEND", "")
            or getattr(getattr(config, "orchestrator", None), "backend", "")
        )
        event_log = event_log_from_project(state_dir, config=config)
        return JSONResponse(project_gate_projection(
            state_dir,
            config=config,
            project_root=project_root,
            operator_backends=_operator_backend_options(
                configured_backend=configured_backend,
            ),
            allowed_actions=KANBAN_AGENT_ALLOWED_ACTIONS,
            web_token_configured=_web_action_token_configured(),
            web_authorization_available=_web_action_authorization_available(),
            web_mutation_mode=_web_mutation_mode(),
            events=event_log.read_all(),
        ))

    @app.get("/api/hook-registry")
    def hook_registry() -> JSONResponse:
        event_log = event_log_from_project(state_dir, config=config)
        return JSONResponse(project_hook_registry(
            state_dir,
            config=config,
            project_root=project_root,
            events=event_log.read_all(),
        ))

    @app.get("/api/workflow/graph")
    def workflow_graph() -> JSONResponse:
        return JSONResponse(_workflow_graph(state_dir, config=config))

    @app.get("/api/execution-patterns")
    def execution_patterns() -> JSONResponse:
        from zf.runtime.execution_patterns import project_execution_patterns

        return JSONResponse(project_execution_patterns(config, state_dir=state_dir))

    @app.get("/api/channels")
    def channels(require_fresh: bool = True) -> JSONResponse:
        from zf.runtime.channel_projection import project_channels
        from zf.web.projections import read_model

        try:
            projected = read_model.channel_summary(
                state_dir,
                config=config,
                require_fresh=require_fresh,
            )
            if projected is not None:
                return JSONResponse(projected)
        except Exception:
            pass
        return JSONResponse(project_channels(state_dir))

    @app.get("/api/channels/{channel_id}")
    def channel_detail(channel_id: str) -> JSONResponse:
        from zf.runtime.channel_projection import (
            DEFAULT_CHANNEL_IDS,
            project_channel,
            project_empty_channel,
        )

        detail = project_channel(state_dir, channel_id)
        if detail is None:
            if channel_id.strip().lower() in DEFAULT_CHANNEL_IDS:
                return JSONResponse(project_empty_channel(channel_id))
            raise HTTPException(404, f"channel {channel_id!r} not found")
        return JSONResponse(detail)

    @app.get("/api/channels/{channel_id}/conversation")
    def channel_conversation_page(
        channel_id: str,
        limit: int = 50,
        before: str = "",
    ) -> JSONResponse:
        from zf.runtime.channel_conversation_projection import (
            empty_channel_conversation,
            project_channel_conversation,
        )
        from zf.runtime.channel_projection import DEFAULT_CHANNEL_IDS

        conversation = project_channel_conversation(
            state_dir,
            channel_id,
            limit=limit,
            before=before,
        )
        if conversation is None:
            if channel_id.strip().lower() in DEFAULT_CHANNEL_IDS:
                return JSONResponse(empty_channel_conversation(channel_id))
            raise HTTPException(404, f"channel {channel_id!r} not found")
        return JSONResponse(conversation)

    @app.get("/api/channels/{channel_id}/history/search")
    def channel_history_search(
        channel_id: str,
        q: str = "",
        thread_id: str = "",
        member_id: str = "",
        mention: str = "",
        limit: int = 50,
    ) -> JSONResponse:
        from zf.runtime.channel_projection import search_channel_history

        return JSONResponse(search_channel_history(
            state_dir,
            channel_id,
            q=q,
            thread_id=thread_id,
            member_id=member_id,
            mention=mention,
            limit=limit,
        ))

    @app.post("/api/channels/{channel_id}/messages")
    async def channel_post_message(
        channel_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
        x_idempotency_key: str | None = Header(default=None),
    ) -> JSONResponse:
        payload = await _request_json(request)
        payload["channel_id"] = channel_id
        result = _web_action(
            state_dir,
            "channel-post-message",
            payload=payload,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            x_idempotency_key=x_idempotency_key,
            config=config,
            project_root=project_root,
        )
        status_code = int(result.pop("_status_code", 200))
        return JSONResponse(result, status_code=status_code)

    @app.post("/api/channels/{channel_id}/members/invite")
    async def channel_invite_member(
        channel_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
        x_idempotency_key: str | None = Header(default=None),
    ) -> JSONResponse:
        payload = await _request_json(request)
        payload["channel_id"] = channel_id
        result = _web_action(
            state_dir,
            "channel-invite-member",
            payload=payload,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            x_idempotency_key=x_idempotency_key,
            config=config,
            project_root=project_root,
        )
        status_code = int(result.pop("_status_code", 200))
        return JSONResponse(result, status_code=status_code)

    @app.post("/api/channels/{channel_id}/synthesis")
    async def channel_synthesis(
        channel_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
        x_idempotency_key: str | None = Header(default=None),
    ) -> JSONResponse:
        payload = await _request_json(request)
        payload["channel_id"] = channel_id
        result = _web_action(
            state_dir,
            "channel-synthesis",
            payload=payload,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            x_idempotency_key=x_idempotency_key,
            config=config,
            project_root=project_root,
        )
        status_code = int(result.pop("_status_code", 200))
        return JSONResponse(result, status_code=status_code)

    @app.post("/api/channels/{channel_id}/workflow-request")
    async def channel_workflow_request(
        channel_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
        x_idempotency_key: str | None = Header(default=None),
    ) -> JSONResponse:
        payload = await _request_json(request)
        payload["channel_id"] = channel_id
        result, status_code = run_legacy_channel_workflow_route(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
            default_project_id=default_project_id,
            channel_id=channel_id,
            payload=payload,
            authorization=authorization,
            web_action_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            idempotency_key=x_idempotency_key,
            action_runner=_web_action,
        )
        return JSONResponse(result, status_code=status_code)

    @app.get("/api/web-session")
    def web_session(request: Request) -> JSONResponse:
        return JSONResponse(_web_session_projection(_web_session_cookie(request)))

    @app.post("/api/web-session/unlock")
    async def web_session_unlock(request: Request) -> JSONResponse:
        if "zf.access" in request.scope:
            return JSONResponse({"ok": False, "reason": "session managed by Controller"}, status_code=403)
        payload = await _request_json(request)
        result = _unlock_web_session(
            str(payload.get("passcode") or ""),
            client_id=_request_client_id(request),
        )
        status_code = int(result.pop("_status_code", 200))
        token = result.pop("_session_token", None)
        response = JSONResponse(result, status_code=status_code)
        if result.get("ok") and isinstance(token, str):
            response.set_cookie(
                _WEB_SESSION_COOKIE,
                token,
                httponly=True,
                max_age=_web_session_ttl_seconds(),
                samesite="strict",
                secure=request.url.scheme == "https",
            )
        return response

    @app.post("/api/web-session/lock")
    def web_session_lock(request: Request) -> JSONResponse:
        if "zf.access" in request.scope:
            return JSONResponse({"ok": False, "reason": "session managed by Controller"}, status_code=403)
        token = _web_session_cookie(request)
        if token:
            _WEB_SESSIONS.pop(token, None)
        response = JSONResponse({
            "ok": True,
            "status": "locked",
            "session": _web_session_projection(None),
        })
        response.delete_cookie(_WEB_SESSION_COOKIE)
        return response

    @app.get("/api/operator/session")
    def operator_session() -> JSONResponse:
        return JSONResponse(_operator_session_status(state_dir, project_root=project_root))

    @app.get("/api/operator/output")
    def operator_output(cursor: int = 0, limit: int = 200) -> JSONResponse:
        manager = _operator_session_manager(state_dir, project_root=project_root)
        return JSONResponse(redact_obj(manager.output_since(cursor=max(cursor, 0), limit=limit)))

    @app.get("/api/operator/stream")
    async def operator_stream(request: Request, cursor: int = 0) -> StreamingResponse:
        return StreamingResponse(
            _tail_operator_output(
                state_dir,
                project_root=project_root,
                request=request,
                cursor=max(cursor, 0),
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/operator/start")
    async def operator_start(
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
        x_idempotency_key: str | None = Header(default=None),
    ) -> JSONResponse:
        payload = await _request_json(request)
        result = _web_action(
            state_dir,
            "start-operator-session",
            payload=payload,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            x_idempotency_key=x_idempotency_key,
            config=config,
            project_root=project_root,
            project_id=default_project_id,
            legacy_route=True,
        )
        status_code = int(result.pop("_status_code", 200))
        return JSONResponse(result, status_code=status_code)

    @app.websocket("/api/operator/io")
    async def operator_io(websocket: WebSocket) -> None:
        await _operator_io_socket(
            websocket,
            state_dir=state_dir,
            project_root=project_root,
        )

    @app.websocket("/api/operator/control")
    async def operator_control(websocket: WebSocket) -> None:
        await _operator_control_socket(
            websocket,
            state_dir=state_dir,
            project_root=project_root,
        )

    @app.post("/api/operator/input")
    async def operator_input(
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        auth_error = _web_mutation_auth_error(
            "operator-input",
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
        )
        if auth_error:
            status_code = int(auth_error.pop("_status_code", 403))
            return JSONResponse(auth_error, status_code=status_code)
        payload = await _request_json(request)
        text = str(payload.get("text") or "")
        if not text.strip():
            return JSONResponse(
                {"ok": False, "status": "invalid_payload", "reason": "text is required"},
                status_code=422,
            )
        return JSONResponse(_operator_input(
            state_dir,
            project_root=project_root,
            text=text,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            config=config,
        ))

    @app.post("/api/operator/stop")
    async def operator_stop(
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        auth_error = _web_mutation_auth_error(
            "operator-stop",
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
        )
        if auth_error:
            status_code = int(auth_error.pop("_status_code", 403))
            return JSONResponse(auth_error, status_code=status_code)
        payload = await _request_json(request)
        reason = str(payload.get("reason") or "web stop requested")
        return JSONResponse(_operator_stop(state_dir, project_root=project_root, reason=reason))

    @app.get("/api/skills")
    def skills() -> JSONResponse:
        return JSONResponse(_skills(
            state_dir,
            config=config,
            project_root=project_root,
        ))

    @app.get("/api/events")
    def events(
        limit: int = 100,
        cursor: int | None = None,
        task_id: str | None = None,
        actor: str | None = None,
        type: str | None = None,  # noqa: A002 - API query name is intentional
        prefix: str | None = None,
        failed: bool = False,
        blocked: bool = False,
    ) -> JSONResponse:
        return JSONResponse(_events_page(
            state_dir,
            limit=limit,
            cursor=cursor,
            task_id=task_id,
            actor=actor,
            event_type=type,
            event_prefix=prefix,
            failed=failed,
            blocked=blocked,
            config=config,
        ))

    @app.get("/api/events/{event_id}")
    def event_detail(event_id: str) -> JSONResponse:
        return JSONResponse(_event_detail_payload(state_dir, event_id, config=config))

    @app.get("/api/diagnostics/{trace_id}")
    def diagnostics(trace_id: str) -> JSONResponse:
        return JSONResponse(_diagnostics(state_dir, trace_id))

    @app.get("/api/search")
    def search(q: str = "", limit: int = 50) -> JSONResponse:
        return JSONResponse(_search(state_dir, q=q, limit=limit, config=config))

    @app.post("/api/actions/{action_name}")
    async def action(
        action_name: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
        x_idempotency_key: str | None = Header(default=None),
    ) -> JSONResponse:
        payload = await _request_json(request)
        # OBS-A5-1: offload the synchronous action to a worker thread so a
        # sync:true turn does not block the event loop (see project_action).
        result = await asyncio.to_thread(
            _web_action,
            state_dir,
            action_name,
            payload=payload,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=_web_session_cookie(request),
            x_idempotency_key=x_idempotency_key,
            config=config,
            project_root=project_root,
            project_id=default_project_id,
            legacy_route=True,
        )
        status_code = int(result.pop("_status_code", 200))
        return JSONResponse(result, status_code=status_code)

    @app.get("/api/views/tasks")
    def views_tasks() -> JSONResponse:
        return JSONResponse([asdict(v) for v in _task_views(state_dir)])

    @app.get("/api/views/workers")
    def views_workers() -> JSONResponse:
        return JSONResponse(_agent_view(
            state_dir,
            config=config,
            project_root=project_root,
        ))

    @app.get("/api/views/recent")
    def views_recent(limit: int = 30) -> JSONResponse:
        return JSONResponse(_recent_events(state_dir, limit, config=config))

    @app.get("/api/progress", response_class=PlainTextResponse)
    def progress() -> str:
        path = state_dir / "progress.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    @app.get("/api/instructions/{role}", response_class=PlainTextResponse)
    def instructions(role: str) -> str:
        # Defensive path: only allow filenames matching role pattern
        if "/" in role or "\\" in role or role.startswith("."):
            raise HTTPException(400, "invalid role name")
        path = state_dir / "instructions" / f"{role}.md"
        if not path.exists():
            raise HTTPException(404, f"no instructions for {role}")
        return path.read_text(encoding="utf-8")

    @app.get("/api/briefings/{name}", response_class=PlainTextResponse)
    def briefing(name: str) -> str:
        if "/" in name or "\\" in name or name.startswith("."):
            raise HTTPException(400, "invalid briefing name")
        path = state_dir / "briefings" / name
        if not path.exists():
            raise HTTPException(404, f"no briefing {name}")
        return path.read_text(encoding="utf-8")

    # ---- SSE ----

    @app.get("/api/stream")
    async def stream(request: Request) -> StreamingResponse:
        cursor = _parse_cursor(request.query_params.get("cursor"))
        return StreamingResponse(
            _tail_events(
                state_dir,
                request,
                event_log=event_log_from_project(state_dir, config=config),
                cursor=cursor,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",  # nginx pass-through if proxied
            },
        )

    # doc 68 S3 / E1a: delivery-trace read-only API as a sibling APIRouter
    # mounted here — NOT appended to create_app's inline routes. Must be
    # registered before the catch-all SPA fallback below (first match wins).
    from zf.web.delivery_trace_routes import build_delivery_trace_router

    def _delivery_trace_ctx(project_id: str):
        return _resolve_api_project(
            project_id,
            default_project_id=default_project_id,
            default_state_dir=state_dir,
            default_config=config,
            default_project_root=project_root,
        )

    app.include_router(build_delivery_trace_router(resolve_ctx=_delivery_trace_ctx))

    from zf.web.trace_routes import build_trace_router

    app.include_router(build_trace_router(resolve_ctx=_delivery_trace_ctx))

    # doc94: Loop projection is a read-only sibling router. It stays out of
    # snapshot fan-out and is loaded only when the Loop page/API is requested.
    from zf.web.loop_routes import build_loop_router

    app.include_router(build_loop_router(
        resolve_ctx=_delivery_trace_ctx,
        authorize_mutation=_web_mutation_auth_error,
    ))
    from zf.web.evolution_routes import build_evolution_router
    app.include_router(build_evolution_router(resolve_ctx=_delivery_trace_ctx))
    # Measure Loop projection is the product-delivery metric companion to
    # doc94 loop.v1. It is read-only and stays out of snapshot fan-out.
    from zf.web.measure_loop_routes import build_measure_loop_router

    app.include_router(build_measure_loop_router(resolve_ctx=_delivery_trace_ctx))

    from zf.web.long_run_truth_routes import build_long_run_truth_router

    app.include_router(build_long_run_truth_router(
        resolve_ctx=_delivery_trace_ctx,
        default_state_dir=state_dir,
        default_config=config,
        default_project_root=project_root,
    ))

    from zf.web.task_pipeline_routes import build_task_pipeline_router

    app.include_router(build_task_pipeline_router(
        resolve_ctx=_delivery_trace_ctx,
        default_state_dir=state_dir,
        default_project_root=project_root,
        default_config=config,
    ))

    from zf.web.cost_routes import build_cost_router

    app.include_router(build_cost_router(
        resolve_ctx=_delivery_trace_ctx,
        default_state_dir=state_dir,
    ))

    # B15 (doc 93 §7): plan 审核 pending + operator inbox + plan preview
    from zf.web.plan_health_routes import build_plan_health_router

    app.include_router(
        build_plan_health_router(resolve_ctx=_delivery_trace_ctx),
    )

    # doc96 P5: runtime resources/session mirror/read-only terminal projection.
    from zf.web.runtime_resource_routes import build_runtime_resource_router

    app.include_router(
        build_runtime_resource_router(resolve_ctx=_delivery_trace_ctx),
    )

    app.include_router(terminal_routes.build_terminal_router(resolve_ctx=_delivery_trace_ctx, authorize_mutation=_web_mutation_auth_error, host_config=terminal_routes.terminal_host_config(config)))

    from zf.web.session_control_routes import build_session_control_router

    app.include_router(build_session_control_router(
        resolve_ctx=_delivery_trace_ctx,
        authorize_mutation=_web_mutation_auth_error,
        read_only=read_only,
    ))

    # Overview pulse bands (overview-pulse.v1) — same sibling-router pattern.
    from zf.web.overview_pulse import build_overview_pulse_router

    app.include_router(build_overview_pulse_router(resolve_ctx=_delivery_trace_ctx))

    # Project profile detect/recommend (project-profile.v1, doc 102 §6).
    from zf.web.profile_routes import build_profile_router

    app.include_router(build_profile_router(read_only=read_only, authorize_probe=_web_mutation_auth_error, session_cookie=_web_session_cookie))

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str) -> FileResponse:
        if full_path.startswith(("api/", "assets/", "static/")):
            raise HTTPException(404, "not found")
        index = _ui_index()
        if not index.exists():
            raise HTTPException(500, "web UI index missing")
        return FileResponse(
            index,
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )

    return app


# ----------------- helpers (pure data assembly) -----------------


def _react_dist_dir() -> Path | None:
    index = _REACT_DIST_DIR / "index.html"
    return _REACT_DIST_DIR if index.exists() else None


def _ui_index() -> Path:
    global _react_dist_missing_warned
    react_dist = _react_dist_dir()
    if react_dist is not None:
        return react_dist / "index.html"
    if not _react_dist_missing_warned:
        print("warning: react dist not found; serving static fallback", file=sys.stderr)
        _react_dist_missing_warned = True
    return _STATIC_DIR / "index.html"


def _workspace_overview_payload(
    *,
    default_project_id: str,
    default_state_dir: Path,
    default_config: ZfConfig | None,
    default_project_root: Path,
    default_project_opened_at: str = "",
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    manager = RuntimeManager()
    projects = _workspace_projects_payload(
        default_project_id=default_project_id,
        default_state_dir=default_state_dir,
        default_config=default_config,
        default_project_root=default_project_root,
        default_project_opened_at=default_project_opened_at,
    ).get("items", [])
    for item in projects:
        project_id = str(item.get("project_id") or "")
        lifecycle = item.get("lifecycle") if isinstance(item.get("lifecycle"), dict) else {}
        try:
            context = _resolve_api_project(
                project_id,
                default_project_id=default_project_id,
                default_state_dir=default_state_dir,
                default_config=default_config,
                default_project_root=default_project_root,
                require_initialized=False,
            )
            can_open_board = bool(lifecycle.get("can_open_board"))
            rows.append({
                **manager.overview_row(
                    project_id=project_id,
                    name=str(item.get("name") or project_id),
                    root=context.project_root,
                    state_dir=context.state_dir,
                    config=context.config,
                ),
                "lifecycle": lifecycle,
                "can_open_board": can_open_board,
                "task_counts": _task_counts(context.state_dir) if can_open_board else {},
                "last_event_seq": (
                    _line_count(context.state_dir / "events.jsonl")
                    if can_open_board else 0
                ),
                "resources": (
                    _workspace_resource_summary(context, project_id=project_id)
                    if can_open_board else {}
                ),
            })
        except Exception as exc:
            rows.append({
                "project_id": project_id,
                "name": str(item.get("name") or project_id),
                "root": str(item.get("root") or ""),
                "lifecycle": lifecycle,
                "can_open_board": False,
                "state": "unavailable",
                "reason": str(exc),
            })
    session_counts: dict[str, int] = {}
    for row in rows:
        runtime = row.get("runtime")
        if not isinstance(runtime, dict):
            continue
        tmux_session = str(runtime.get("tmux_session") or "")
        if tmux_session:
            session_counts[tmux_session] = session_counts.get(tmux_session, 0) + 1
    for row in rows:
        runtime = row.get("runtime")
        if not isinstance(runtime, dict):
            continue
        tmux_session = str(runtime.get("tmux_session") or "")
        if tmux_session and session_counts.get(tmux_session, 0) > 1:
            runtime["state"] = "conflicted"
            runtime["reason"] = (
                "tmux session is configured by multiple workspace projects"
            )
    active_project_id = _active_workspace_project_id(
        [row for row in rows if isinstance(row, dict)],
        default_project_id=default_project_id,
    )
    return {
        "schema_version": "workspace.overview.v1",
        "server_default_project_id": default_project_id,
        "active_project_id": active_project_id,
        "active_project_is_server_default": (
            bool(default_project_id) and active_project_id == default_project_id
        ),
        "projects": rows,
    }












def _workspace_resource_summary(
    context: ProjectContext,
    *,
    project_id: str,
) -> dict[str, Any]:
    return {
        "channels": _workspace_channel_summary(context.state_dir),
        "automations": _workspace_automation_summary(
            context.state_dir,
            project_id=project_id,
            project_name=(
                context.config.project.name
                if context.config is not None else context.project_root.name
            ),
        ),
        "operator": _workspace_operator_summary(context),
        "agent_cockpit": _workspace_agent_cockpit_summary(context),
    }






def _workspace_operator_summary(context: ProjectContext) -> dict[str, Any]:
    try:
        session = _operator_session_status(
            context.state_dir,
            project_root=context.project_root,
        )
        return {
            "status": str(session.get("status") or session.get("runtime_status") or "idle"),
            "alive": bool(session.get("alive")),
            "backend": str(session.get("backend") or ""),
            "session_id": str(session.get("session_id") or ""),
        }
    except Exception as exc:
        return {"error": str(exc)}


def _workspace_agent_cockpit_summary(context: ProjectContext) -> dict[str, Any]:
    try:
        agents = _agents(
            context.state_dir,
            config=context.config,
            project_root=context.project_root,
        )
        cockpit = project_agent_cockpit(context.state_dir, agents=agents)
        summary = cockpit.get("summary", {})
        return summary if isinstance(summary, dict) else {}
    except Exception as exc:
        return {"error": str(exc)}






def _snapshot(
    state_dir: Path,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
    web_session_token: str | None = None,
) -> dict:
    events_path = state_dir / "events.jsonl"
    seq = _line_count(events_path) if events_path.exists() else 0
    project_root = _resolve_project_root_for_state(state_dir, project_root)
    roles = _safe_snapshot_projection(
        "roles",
        [],
        lambda: _roles(state_dir, config=config),
    )
    workdirs = _safe_snapshot_projection(
        "workdirs",
        [],
        lambda: _workdirs(state_dir, config=config, project_root=project_root),
    )
    agents = _safe_snapshot_projection(
        "agents",
        [],
        lambda: _agents(
            state_dir,
            config=config,
            project_root=project_root,
            workdirs_snapshot=workdirs,
        ),
    )
    agent_view = _safe_snapshot_projection(
        "agent_view",
        {},
        lambda: _agent_view(
            state_dir,
            config=config,
            project_root=project_root,
            agents=agents,
        ),
    )
    runtime = _safe_snapshot_projection(
        "runtime",
        {},
        lambda: _runtime(
            state_dir,
            config=config,
            project_root=project_root,
            web_session_token=web_session_token,
        ),
    )
    configured_operator_backend = _canonical_operator_backend(
        os.environ.get("ZF_KANBAN_AGENT_BACKEND", "")
        or getattr(getattr(config, "orchestrator", None), "backend", "")
    )
    from zf.runtime.channel_projection import project_channels
    from zf.runtime.execution_patterns import project_execution_patterns

    return {
        "seq": seq,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project": {
            "project_id": _default_project_id(config=config, project_root=project_root),
            "name": (
                config.project.name
                if config is not None and config.project.name else project_root.name
            ),
            "description": (
                config.project.description
                if config is not None else ""
            ),
            "root": str(project_root),
            "state_dir": str(state_dir),
        },
        "tasks": _safe_snapshot_projection(
            "tasks", [], lambda: _kanban(state_dir, config=config, project_root=project_root)
        ),
        "archive_tasks": _safe_snapshot_projection(
            "archive_tasks", [], lambda: _archive_tasks(state_dir, include_active=False, config=config)
        ),
        # R3: delivery features computed once and shared with the features
        # section (each independently ran the full fallback scan, 2x1.4s).
        "delivery_features": (_delivery_shared := _safe_snapshot_projection(
            "delivery_features", [], lambda: _delivery_features(state_dir, config=config)
        )),
        "features": _safe_snapshot_projection(
            "features", [], lambda: _features(state_dir, delivery_features=_delivery_shared)
        ),
        "metrics_snapshot": _safe_snapshot_projection(
            "metrics_snapshot", {}, lambda: _metrics_snapshot_projection(state_dir, config=config)
        ),
        "long_run_truth": _safe_snapshot_projection(
            "long_run_truth",
            {},
            lambda: _read_long_run_truth(state_dir, config=config),
        ),
        "fleet_stats": _safe_snapshot_projection(
            "fleet_stats", {}, lambda: _fleet_stats_projection(state_dir, config=config)
        ),
        "provider_health": _safe_snapshot_projection(
            "provider_health", {}, lambda: _provider_health_projection(state_dir)
        ),
        "traces": _safe_snapshot_projection(
            "traces", [], lambda: _traces(state_dir, config=config)
        ),
        "fanouts": _safe_snapshot_projection(
            "fanouts", [], lambda: _fanouts(state_dir, config=config)
        ),
        "channels": _safe_snapshot_projection(
            "channels", [], lambda: project_channels(state_dir).get("channels", [])
        ),
        "automations": _safe_snapshot_projection(
            "automations",
            [],
            lambda: project_automations(
                state_dir,
                events=_events_read_days(state_dir, 14, config=config),
                project_id=_default_project_id(config=config, project_root=project_root),
                project_name=(
                    config.project.name
                    if config is not None else project_root.name
                ),
            ),
        ),
        "execution_patterns": _safe_snapshot_projection(
            "execution_patterns",
            {},
            lambda: project_execution_patterns(config, state_dir=state_dir),
        ),
        "candidates": _safe_snapshot_projection(
            "candidates", [], lambda: _candidates(state_dir, config=config)
        ),
        "runs": _safe_snapshot_projection(
            "runs", [], lambda: _runs_index(state_dir, project_root=project_root).get("runs", [])
        ),
        "active_runs": _safe_snapshot_projection(
            "active_runs",
            [],
            lambda: _active_runs(state_dir, project_root=project_root).get("active_runs", []),
        ),
        "agents": agents,
        "agent_view": agent_view,
        "agent_live": _safe_snapshot_projection(
            "agent_live", {}, lambda: project_agent_live(state_dir, events=_events_read_days(state_dir, 7, config=config))
        ),
        "assignment_routes": _safe_snapshot_projection(
            "assignment_routes", {}, lambda: project_assignment_routes(state_dir)
        ),
        "agent_cockpit": _safe_snapshot_projection(
            "agent_cockpit", {}, lambda: project_agent_cockpit(state_dir, events=_events_read_days(state_dir, 7, config=config), agents=agents)
        ),
        "recovery": _safe_snapshot_projection(
            "recovery", {}, lambda: project_recovery_catalog(state_dir)
        ),
        "pause_lifecycle": _safe_snapshot_projection(
            "pause_lifecycle", {}, lambda: project_pause_lifecycle(state_dir)
        ),
        "gate_projection": _safe_snapshot_projection(
            "gate_projection",
            {},
            lambda: project_gate_projection(
                state_dir,
                config=config,
                project_root=project_root,
                operator_backends=_operator_backend_options(
                    configured_backend=configured_operator_backend,
                ),
                allowed_actions=KANBAN_AGENT_ALLOWED_ACTIONS,
                web_token_configured=_web_action_token_configured(),
                web_authorization_available=_web_action_authorization_available(),
                web_mutation_mode=_web_mutation_mode(),
            ),
        ),
        "hook_registry": _safe_snapshot_projection(
            "hook_registry",
            {},
            lambda: project_hook_registry(
                state_dir,
                config=config,
                project_root=project_root,
            ),
        ),
        "provider_capabilities": _safe_snapshot_projection(
            "provider_capabilities",
            {},
            lambda: project_provider_capabilities(
                config=config,
                operator_backends=_operator_backend_options(
                    configured_backend=configured_operator_backend,
                ),
            ),
        ),
        "runtime_snapshots": _safe_snapshot_projection(
            "runtime_snapshots",
            {},
            lambda: _runtime_snapshots(state_dir, project_root=project_root),
        ),
        "spine_review": _safe_snapshot_projection(
            "spine_review",
            {},
            lambda: project_spine_review_insight(
                state_dir,
                project_id=_default_project_id(config=config, project_root=project_root),
            ),
        ),
        "mutation_audit": _safe_snapshot_projection(
            "mutation_audit", {}, lambda: project_mutation_audit(state_dir)
        ),
        "worktree_drift": _safe_snapshot_projection(
            "worktree_drift", {}, lambda: project_worktree_drift_audit(state_dir)
        ),
        "roles": roles,
        "workdirs": workdirs,
        "skills": _safe_snapshot_projection(
            "skills", [], lambda: _skills(state_dir, config=config, project_root=project_root)
        ),
        "cost": _safe_snapshot_projection("cost", {}, lambda: _cost(state_dir)),
        "workers": _safe_snapshot_projection(
            "workers", [], lambda: _workers(state_dir, config=config)
        ),
        "runtime": runtime,
    }


def _snapshot_slice(
    state_dir: Path,
    *,
    slice_name: str,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
    web_session_token: str | None = None,
    board_cards: dict | None = None,
) -> dict:
    if slice_name == "observability-summary":
        from zf.web.snapshot_observability import observability_snapshot
        return observability_snapshot(state_dir, config=config, project_root=project_root, web_session_token=web_session_token)
    if slice_name == "observability":
        data = _snapshot(
            state_dir,
            config=config,
            project_root=project_root,
            web_session_token=web_session_token,
        )
        data["snapshot_slice"] = "observability"
        return data

    project_root = _resolve_project_root_for_state(state_dir, project_root)
    data = _snapshot_base(state_dir, config=config, project_root=project_root)
    data.update(_snapshot_empty_defaults())
    data["snapshot_slice"] = slice_name

    if slice_name in {"light", "board"}:
        data.update({
            "tasks": board_cards["tasks"] if slice_name == "board" and board_cards is not None else _safe_snapshot_projection(
                "tasks", [], lambda: _kanban(state_dir, config=config, include_detail_bodies=slice_name != "board", project_root=project_root)
            ),
            "archive_tasks": board_cards["archive_tasks"] if slice_name == "board" and board_cards is not None else _safe_snapshot_projection(
                "archive_tasks", [], lambda: _archive_tasks(state_dir, include_active=False, config=config)
            ),
            "delivery_features": (_light_delivery := _safe_snapshot_projection(
                "delivery_features", [], lambda: _delivery_features(state_dir, config=config)
            )),
            "features": _safe_snapshot_projection(
                "features", [], lambda: _features(state_dir, delivery_features=_light_delivery)
            ),
            "channels": _safe_snapshot_projection(
                "channels", [], lambda: _snapshot_channel_list(state_dir, config=config)
            ),
            "runtime": _light_runtime_projection(
                state_dir,
                config=config,
                web_session_token=web_session_token,
            ),
            "event_projection": _safe_snapshot_projection(
                "event_projection",
                {},
                lambda: _event_projection_status(state_dir),
            ),
            "cost": _safe_snapshot_projection("cost", _empty_cost_projection(), lambda: _cost(state_dir)),
        })
        return data

    if slice_name == "runtime":
        roles = _safe_snapshot_projection(
            "roles", [], lambda: _roles(state_dir, config=config)
        )
        workdirs = _safe_snapshot_projection(
            "workdirs", [], lambda: _workdirs(state_dir, config=config, project_root=project_root)
        )
        agents = _safe_snapshot_projection(
            "agents",
            [],
            lambda: _agents(
                state_dir,
                config=config,
                project_root=project_root,
                workdirs_snapshot=workdirs,
            ),
        )
        data.update({
            "roles": roles,
            "workdirs": workdirs,
            "agents": agents,
            "agent_view": _safe_snapshot_projection(
                "agent_view",
                {},
                lambda: _agent_view(
                    state_dir,
                    config=config,
                    project_root=project_root,
                    agents=agents,
                ),
            ),
            "agent_live": _safe_snapshot_projection(
                "agent_live", {}, lambda: project_agent_live(state_dir, events=_events_read_days(state_dir, 7, config=config))
            ),
            "agent_cockpit": _safe_snapshot_projection(
                "agent_cockpit", {}, lambda: project_agent_cockpit(state_dir, events=_events_read_days(state_dir, 7, config=config), agents=agents)
            ),
            "runtime": _safe_snapshot_projection(
                "runtime",
                _empty_runtime_projection(),
                lambda: _runtime(
                    state_dir,
                    config=config,
                    project_root=project_root,
                    web_session_token=web_session_token,
                ),
            ),
            "skills": _safe_snapshot_projection(
                "skills", _empty_skills_projection(), lambda: _skills(state_dir, config=config, project_root=project_root)
            ),
            "cost": _safe_snapshot_projection("cost", _empty_cost_projection(), lambda: _cost(state_dir)),
            "workers": _safe_snapshot_projection(
                "workers", [], lambda: _workers(state_dir, config=config)
            ),
        })
        return data

    data["snapshot_slice"] = "unknown"
    return data


def _snapshot_base(
    state_dir: Path,
    *,
    config: ZfConfig | None,
    project_root: Path,
) -> dict:
    events_path = state_dir / "events.jsonl"
    seq = _line_count(events_path) if events_path.exists() else 0
    return {
        "seq": seq,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project": {
            "project_id": _default_project_id(config=config, project_root=project_root),
            "name": (
                config.project.name
                if config is not None and config.project.name else project_root.name
            ),
            "description": (
                config.project.description
                if config is not None else ""
            ),
            "root": str(project_root),
            "state_dir": str(state_dir),
        },
    }


def _snapshot_empty_defaults() -> dict:
    return {
        "tasks": [],
        "archive_tasks": [],
        "features": [],
        "delivery_features": [],
        "metrics_snapshot": {},
        "long_run_truth": {},
        "fleet_stats": {},
        "provider_health": {},
        "traces": [],
        "fanouts": [],
        "channels": [],
        "automations": [],
        "execution_patterns": {},
        "candidates": [],
        "runs": [],
        "active_runs": [],
        "agents": [],
        "agent_view": {},
        "agent_live": {},
        "assignment_routes": {},
        "agent_cockpit": {},
        "recovery": {},
        "pause_lifecycle": {},
        "gate_projection": {},
        "hook_registry": {},
        "provider_capabilities": {},
        "runtime_snapshots": {},
        "spine_review": {},
        "mutation_audit": {},
        "worktree_drift": {},
        "roles": [],
        "workdirs": [],
        "skills": _empty_skills_projection(),
        "cost": _empty_cost_projection(),
        "workers": [],
        "runtime": _empty_runtime_projection(),
    }


def _project_runtime_state(state_dir: Path, *, config: ZfConfig | None = None) -> str:
    """Truthful project runtime state for read projections.

    A fresh event only proves that something wrote the ledger, not that the
    watcher still exists. Treat an active watcher guard or an exact configured
    tmux session as host proof; otherwise report RuntimeManager's stopped/
    unknown result.
    """
    if ".archived" in state_dir.name:
        return "archived"

    try:
        session = yaml.safe_load(
            (state_dir / "session.yaml").read_text(encoding="utf-8")
        ) or {}
        guard = json.loads(
            (state_dir / "processes" / "watcher.pid.json").read_text(
                encoding="utf-8"
            )
        )
        watcher_pid = int(guard.get("owner_pid") or 0)
        watcher_active = (
            str(session.get("runtime_state") or "") in {"active", "running"}
            and str(guard.get("component") or "watcher") == "watcher"
            and watcher_pid > 1
        )
        if watcher_active:
            os.kill(watcher_pid, 0)
            return "running"
    except PermissionError:
        # A process owned by another account is still valid host proof.
        return "running"
    except (
        FileNotFoundError,
        OSError,
        ValueError,
        TypeError,
        json.JSONDecodeError,
        yaml.YAMLError,
    ):
        pass

    try:
        from zf.core.workspace.runtime_manager import RuntimeManager

        return RuntimeManager().status(
            state_dir=state_dir, config=config, project_id="",
        ).state
    except Exception:
        return "unknown"


def _project_chat_surface(config: ZfConfig | None) -> dict:
    return _light_operator_agent_surface(configured_backend=_canonical_operator_backend(
        os.environ.get("ZF_KANBAN_AGENT_BACKEND", "")
        or getattr(getattr(config, "orchestrator", None), "backend", "")
    ))


def _light_runtime_projection(
    state_dir: Path,
    *,
    config: ZfConfig | None = None,
    web_session_token: str | None = None,
) -> dict:
    runtime = _empty_runtime_projection()
    events_path = state_dir / "events.jsonl"
    web_session = _web_session_projection(web_session_token)
    runtime_state = _project_runtime_state(state_dir, config=config)
    runtime.update({
        # Truthful liveness (was hardcoded True): an archived project rendering
        # "live" with running workers is a trust killer (F0-B).
        "live": runtime_state in ("running", "unknown"),
        "runtime_state": runtime_state,
        "mode": "snapshot-light",
        "state_dir": str(state_dir),
        "seq": _line_count(events_path) if events_path.exists() else 0,
        "actions": {
            "mutation_enabled": _web_action_authorization_available(),
            "mutation_mode": _web_mutation_mode(),
            "allowed": sorted(_ALLOWED_WEB_ACTIONS),
            "requires_token": web_session["mode"] == "token_required",
        },
        "web_session": web_session,
        "agent_surface": _project_chat_surface(config),
        "sessions": {
            "count": len(_role_session_ids(state_dir)),
            "tmux_session": getattr(config.session, "tmux_session", "")
            if config is not None else "",
            "tmux_layout": getattr(config.session, "tmux_layout", "")
            if config is not None else "",
        },
    })
    return runtime


def _event_projection_status(state_dir: Path) -> dict:
    try:
        from zf.web.projections import read_model

        status = read_model.projection_status(state_dir)
        return {
            "schema_version": status.get("schema_version", "event-read-model.v1"),
            "projection_state": status.get("projection_state", "unknown"),
            "source_seq": status.get("source_seq", 0),
            "projected_seq": status.get("projected_seq", 0),
            "projection_lag": status.get("projection_lag"),
            "segment_count": status.get("segment_count", 0),
            "total_bytes": status.get("total_bytes", 0),
            "updated_at": status.get("updated_at", ""),
            "source": "read_model.sqlite",
        }
    except Exception as exc:
        return {
            "schema_version": "event-read-model.v1",
            "projection_state": "unavailable",
            "error": str(exc),
        }


def _event_detail_payload(
    state_dir: Path,
    event_id: str,
    *,
    config: ZfConfig | None = None,
) -> dict:
    event_id = str(event_id or "").strip()
    if not event_id:
        raise HTTPException(404, "event id is required")
    try:
        from zf.web.projections import read_model

        hydrated = read_model.hydrate_event_by_id(state_dir, event_id, config=config)
        if hydrated is not None:
            seq, event = hydrated
            payload = _event_to_dict(seq, event)
            payload["payload_slim"] = False
            return {
                "schema_version": "event-detail.v1",
                "event_id": event_id,
                "event": payload,
                "source": "read_model.sqlite",
            }
    except Exception:
        pass
    for seq, event in _events_with_seq(state_dir, config=config):
        if str(getattr(event, "id", "") or "") == event_id:
            payload = _event_to_dict(seq, event)
            payload["payload_slim"] = False
            return {
                "schema_version": "event-detail.v1",
                "event_id": event_id,
                "event": payload,
                "source": "events.jsonl",
            }
    raise HTTPException(404, f"event {event_id!r} not found")


def _empty_skills_projection() -> dict:
    return {
        "loaded": [],
        "enabled": [],
        "pool": [],
        "warnings": [],
        "lock_file": "",
    }


def _empty_cost_projection() -> dict:
    return {
        "total_usd": 0,
        "per_role": {},
    }


def _snapshot_channel_list(
    state_dir: Path,
    *,
    config: ZfConfig | None = None,
) -> list[dict]:
    try:
        from zf.web.projections import read_model

        projected = read_model.channel_summary(state_dir, config=config)
        if projected is not None:
            return list(projected.get("channels") or [])
    except Exception:
        pass
    from zf.runtime.channel_projection import project_channels

    return list(project_channels(state_dir).get("channels", []))














































































































def _agent_view(
    state_dir: Path,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
    agents: list[dict] | None = None,
) -> dict:
    """Agent View read model for the Web cockpit.

    The projection is worker-instance-first and intentionally read-only.
    It includes configured roles plus runtime-only instances restored from
    role_sessions.yaml, such as future autoscaled dev-auto-* workers.
    """
    projected_agents = agents if agents is not None else _agents(
        state_dir,
        config=config,
        project_root=project_root,
    )
    workers = [
        dict(agent)
        for agent in projected_agents
        if agent.get("agent_kind") != "web_surface"
    ]
    workers.sort(key=lambda item: (
        str(item.get("parent_role") or item.get("role_type") or ""),
        str(item.get("instance_id") or ""),
    ))
    queue_projection = _agent_view_queue_projection(
        state_dir,
        config=config,
        workers=workers,
    )
    try:
        from zf.runtime.dispatch_diagnostics import build_dispatch_diagnostics

        dispatch_diagnostics = build_dispatch_diagnostics(
            state_dir,
            config=config,
            project_root=project_root,
            events=_events_read_days(state_dir, 1, config=config),
        )
    except Exception:
        dispatch_diagnostics = {
            "loop": {},
            "worker_availability": [],
            "notifications": [],
            "ready_task_count": 0,
            "dispatchable_worker_count": 0,
        }
    try:
        from zf.runtime.owner_visible_delivery import project_owner_visible_inbox

        owner_visible_inbox = project_owner_visible_inbox(state_dir)
    except Exception:
        owner_visible_inbox = {
            "schema_version": "owner.visible_message.inbox.v0",
            "summary": {"total": 0, "pending": 0, "failed": 0, "delivered": 0},
            "pending": [],
            "failed": [],
            "recent": [],
            "error": "projection_failed",
        }

    groups: dict[str, dict] = {}
    attention: list[dict] = []
    for worker in workers:
        role = str(worker.get("parent_role") or worker.get("role_type") or "unknown")
        origin = str(worker.get("origin") or "runtime")
        group = groups.setdefault(role, {
            "role": role,
            "count": 0,
            "static_count": 0,
            "autoscale_count": 0,
            "runtime_count": 0,
            "attention_count": 0,
            "worker_ids": [],
        })
        group["count"] += 1
        group["worker_ids"].append(worker.get("instance_id", ""))
        if origin == "static":
            group["static_count"] += 1
        elif origin == "autoscale":
            group["autoscale_count"] += 1
        else:
            group["runtime_count"] += 1

        attention_state = str(worker.get("attention_state") or "idle")
        if _attention_state_needs_operator(attention_state):
            group["attention_count"] += 1
            attention.append({
                "instance_id": worker.get("instance_id", ""),
                "parent_role": role,
                "attention_state": attention_state,
                "lifecycle_state": worker.get("lifecycle_state", ""),
                "task_id": worker.get("task_id", "") or worker.get("active_task", ""),
                "reason": worker.get("needs_input_reason", "")
                or worker.get("provider_stop_reason", "")
                or worker.get("last_output_summary", ""),
                "last_event_type": worker.get("last_event_type", ""),
                "last_event_seq": worker.get("last_event_seq", 0),
            })
    for role, summary in queue_projection.get("by_role", {}).items():
        group = groups.setdefault(role, {
            "role": role,
            "count": 0,
            "static_count": 0,
            "autoscale_count": 0,
            "runtime_count": 0,
            "attention_count": 0,
            "worker_ids": [],
        })
        group["queue"] = summary
        if summary.get("needs_attention_count", 0):
            group["needs_attention"] = True

    selected = ""
    if attention:
        selected = str(attention[0].get("instance_id") or "")
    elif workers:
        selected = str(workers[0].get("instance_id") or "")

    return {
        "mode": "autopilot_cockpit",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "state_dir": str(state_dir),
        "role_groups": sorted(groups.values(), key=lambda item: item["role"]),
        "attention": attention,
        "owner_visible_inbox": owner_visible_inbox,
        "queue_waiting": queue_projection,
        "dispatch_diagnostics": dispatch_diagnostics,
        "workers": workers,
        "selected_instance_id": selected,
        "write_boundary": {
            "tab_selection": "read_only_projection",
            "writes": "kernel_action_path_only",
            "manual_assign_default": "disabled_in_autopilot",
        },
    }



























def _agents(
    state_dir: Path,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
    workdirs_snapshot: list[dict] | None = None,
    *,
    include_details: bool = True,
) -> list[dict]:
    """Runtime-facing agent projection for the Web UI.

    This is a read model over zf.yaml, role_sessions.yaml, events, cost,
    and workdir probes. It intentionally does not expose a control path
    to tmux or backend sessions.
    """
    project_root = _resolve_project_root_for_state(state_dir, project_root)
    roles = _roles(state_dir, config=config)
    workdirs = {
        str(item.get("instance_id") or ""): item
        for item in (
            workdirs_snapshot
            if workdirs_snapshot is not None
            else [] if not include_details else _workdirs(
                state_dir,
                config=config,
                project_root=project_root,
            )
        )
    }
    sessions = _role_session_ids(state_dir)
    heartbeat = _last_event_by_actor(state_dir, config=config)
    state_by_actor = _worker_states(state_dir, config=config)
    cost_by_instance = _cost_by_instance(state_dir)
    signals = _worker_signal_index(state_dir, config=config)

    out: list[dict] = []
    surface = _operator_agent_surface(
        state_dir,
        config=config,
        project_root=project_root,
        include_details=include_details,
    )
    out.append({
        "instance_id": "kanban-agent",
        "parent_role": "kanban-agent",
        "origin": "web_surface",
        "role_type": "kanban-agent",
        "role_kind": "operator",
        "agent_kind": "web_surface",
        "layer": "web_operator",
        "control_scope": "projection_explain_action_request",
        "backend": surface["backend"],
        "model": "",
        "transport": "web-terminal" if surface["terminal_backed"] else "projection",
        "skills": list(surface["capabilities"]),
        "plugins": [],
        "agent": "operator",
        "runtime_state": surface["status"],
        "state": surface["status"],
        "lifecycle_state": "healthy" if surface["status"] == "active" else surface["status"],
        "attention_state": "idle",
        "active_task": "",
        "task_id": "",
        "session_id": surface["session_id"],
        "session_path": str(state_dir / "operator" / "kanban-agent.json"),
        "spawned_at": surface["started_at"],
        "last_heartbeat": "",
        "cost": cost_by_instance.get("kanban-agent", _empty_cost_summary()),
        "workdir": str(project_root),
        "project_path": str(project_root),
        "cwd": str(project_root),
        "worktree_path": str(project_root),
        "branch_or_ref": _git_branch_or_ref(project_root) if include_details else "",
        "branch": _git_branch_or_ref(project_root) if include_details else "",
        "commit": _git_commit(project_root) if include_details else "",
        "dirty": _git_dirty(project_root) if include_details else None,
        "workdir_mode": "operator-read-mostly",
        "last_event_seq": 0,
        "last_event_type": "",
        "last_output_summary": "",
        "needs_input_reason": "",
        "provider_stop_reason": "",
        "context_usage_ratio": None,
        "allowed_actions": ["peek", "logs"],
        "capabilities": list(surface["capabilities"]),
        "forbidden": list(surface["forbidden"]),
        "shared_context": surface.get("shared_context", {}),
        "skills_available": surface.get("skills_available", {}),
        "boundary": surface.get("boundary", {}),
        "debug": {
            "transport": "web-terminal" if surface["terminal_backed"] else "projection",
            "log_path": "",
            "briefing_paths": [],
            "attach_hint": "zaofu agent uses controlled Web actions; no role pane attach",
            "tmux_session": "",
            "tmux_target": "",
            "state_inference": "projection_not_truth",
        },
    })
    has_configured_orchestrator = any(
        str(role.get("instance_id") or role.get("name") or "") == "orchestrator"
        for role in roles
    )
    if config is not None and not has_configured_orchestrator:
        orchestrator_state = "running" if (state_dir / "loop.lock").exists() else "not_running"
        orchestrator_signal = signals.get("orchestrator", {})
        orchestrator_lifecycle = _derive_lifecycle_state(
            orchestrator_state,
            active_task="",
            signal=orchestrator_signal,
        )
        orchestrator_attention = _derive_attention_state(
            lifecycle_state=orchestrator_lifecycle,
            runtime_state=orchestrator_state,
            active_task="",
            signal=orchestrator_signal,
        )
        out.append({
            "instance_id": "orchestrator",
            "parent_role": "orchestrator",
            "origin": "static",
            "role_type": "orchestrator",
            "role_kind": "control",
            "agent_kind": "control",
            "layer": "layer2_brain",
            "control_scope": "planning_dispatch_recovery",
            "backend": config.orchestrator.backend,
            "model": config.orchestrator.model,
            "skills": [],
            "plugins": [],
            "agent": "",
            "runtime_state": state_by_actor.get("orchestrator", orchestrator_state),
            "state": state_by_actor.get("orchestrator", orchestrator_state),
            "lifecycle_state": orchestrator_lifecycle,
            "attention_state": orchestrator_attention,
            "active_task": "",
            "task_id": "",
            "session_id": sessions.get("orchestrator", ""),
            "session_path": "",
            "spawned_at": "",
            "last_heartbeat": heartbeat.get("orchestrator", ""),
            "cost": cost_by_instance.get("orchestrator", _empty_cost_summary()),
            "workdir": str(project_root),
            "project_path": str(project_root),
            "cwd": str(project_root),
            "worktree_path": str(project_root),
            "branch_or_ref": _git_branch_or_ref(project_root) if include_details else "",
            "branch": _git_branch_or_ref(project_root) if include_details else "",
            "commit": _git_commit(project_root) if include_details else "",
            "dirty": _git_dirty(project_root) if include_details else None,
            "workdir_mode": "project-root",
            "last_event_seq": orchestrator_signal.get("last_event_seq", 0),
            "last_event_type": orchestrator_signal.get("last_event_type", ""),
            "last_output_summary": orchestrator_signal.get("last_output_summary", ""),
            "needs_input_reason": orchestrator_signal.get("needs_input_reason", ""),
            "provider_stop_reason": orchestrator_signal.get("provider_stop_reason", ""),
            "context_usage_ratio": orchestrator_signal.get("context_usage_ratio"),
            "allowed_actions": _allowed_worker_actions(
                origin="static",
                lifecycle_state=orchestrator_lifecycle,
                attention_state=orchestrator_attention,
                active_task="",
            ),
            "debug": {} if not include_details else _agent_debug_projection(
                state_dir,
                instance_id="orchestrator",
                transport="tmux",
                config=config,
                project_root=project_root,
            ),
        })

    _freshness_index = None  # shared per-request task/actor event index (RF-1)
    for role in roles:
        instance_id = str(role.get("instance_id") or "")
        workdir = workdirs.get(instance_id, {})
        role_type = str(role.get("name") or instance_id.split("-")[0])
        role_kind = str(role.get("role_kind") or "")
        agent_kind, layer, control_scope = _agent_classification(role_type, role_kind)
        active_task = str(role.get("active_task") or "")
        runtime_state = str(role.get("state") or "unknown")
        signal = signals.get(instance_id, {})
        freshness = {}
        if active_task:
            try:
                from zf.runtime.long_horizon import project_state_freshness
                from zf.web.projections.events import task_event_index

                if _freshness_index is None:
                    _freshness_index = task_event_index(state_dir, config=config)
                freshness = project_state_freshness(
                    state_dir,
                    task_id=active_task,
                    actor=instance_id,
                    index=_freshness_index,
                )
            except Exception:
                freshness = {}
        elif signal:
            freshness = {
                "last_event_at": signal.get("last_activity_at", ""),
                "context_usage_ratio": signal.get("context_usage_ratio"),
            }
        lifecycle_state = _derive_lifecycle_state(
            runtime_state,
            active_task=active_task,
            signal=signal,
        )
        attention_state = _derive_attention_state(
            lifecycle_state=lifecycle_state,
            runtime_state=runtime_state,
            active_task=active_task,
            signal=signal,
        )
        origin = str(role.get("origin") or "static")
        cwd = str(workdir.get("project_path") or workdir.get("workdir") or "")
        out.append({
            "instance_id": instance_id,
            "parent_role": str(role.get("parent_role") or role_type),
            "origin": origin,
            "role_type": role_type,
            "role_kind": role_kind,
            "agent_kind": agent_kind,
            "layer": layer,
            "control_scope": control_scope,
            "backend": role.get("backend", ""),
            "model": role.get("model", ""),
            "transport": role.get("transport", ""),
            "skills": list(role.get("skills", []) or []),
            "plugins": list(role.get("plugins", []) or []),
            "agent": role.get("agent", ""),
            "runtime_state": runtime_state,
            "state": runtime_state,
            "lifecycle_state": lifecycle_state,
            "attention_state": attention_state,
            "active_task": active_task,
            "task_id": active_task,
            "session_id": role.get("session_id", ""),
            "session_path": role.get("session_path", ""),
            "spawned_at": role.get("spawned_at", ""),
            "last_heartbeat": role.get("last_heartbeat", ""),
            "cost": role.get("cost", _empty_cost_summary()),
            "workdir": workdir.get("workdir", ""),
            "project_path": workdir.get("project_path", ""),
            "cwd": cwd,
            "worktree_path": workdir.get("project_path", ""),
            "branch_or_ref": workdir.get("branch_or_ref", ""),
            "branch": workdir.get("branch", ""),
            "commit": workdir.get("commit", ""),
            "dirty": bool(workdir.get("dirty", False)) if include_details else None,
            "workdir_mode": workdir.get("mode", ""),
            "last_event_seq": signal.get("last_event_seq", 0),
            "last_event_type": signal.get("last_event_type", ""),
            "last_output_summary": signal.get("last_output_summary", ""),
            "needs_input_reason": signal.get("needs_input_reason", ""),
            "provider_stop_reason": signal.get("provider_stop_reason", ""),
            "context_usage_ratio": signal.get("context_usage_ratio"),
            "freshness": freshness,
            "allowed_actions": _allowed_worker_actions(
                origin=origin,
                lifecycle_state=lifecycle_state,
                attention_state=attention_state,
                active_task=active_task,
            ),
            "debug": {} if not include_details else _agent_debug_projection(
                state_dir,
                instance_id=instance_id,
                transport=str(role.get("transport", "") or "tmux"),
                config=config,
                project_root=project_root,
            ),
        })
    # Liveness gate (F0-B): role_sessions.yaml persists last-known worker
    # states; on an archived/stopped project those must not render as current
    # ("19 workers running" on an archive). Annotate instead of erasing so the
    # UI can show "last known (stale)".
    project_runtime_state = _project_runtime_state(state_dir, config=config)
    if project_runtime_state != "running":
        for worker in out:
            worker["stale"] = True
            worker["project_runtime_state"] = project_runtime_state
    return out






























def _runtime(
    state_dir: Path,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
    web_session_token: str | None = None,
) -> dict:
    events_path = state_dir / "events.jsonl"
    providers: dict[str, int] = {}
    roles = list(config.roles) if config is not None else []
    for role in roles:
        providers[role.backend or "unknown"] = providers.get(role.backend or "unknown", 0) + 1
    validation_report = _read_json_file(state_dir / "config" / "validation-report.json")
    web_session = _web_session_projection(web_session_token)
    agent_surface = _operator_agent_surface(
        state_dir,
        config=config,
        project_root=project_root,
    )
    try:
        from zf.runtime.runtime_resources import build_runtime_resource_projection

        resources = build_runtime_resource_projection(
            state_dir,
            config=config,
            project_root=project_root,
        )
    except Exception as exc:
        resources = {
            "schema_version": "runtime-resources.v1",
            "error": str(exc),
        }
    runtime_state = _project_runtime_state(state_dir, config=config)
    return {
        "mode": "write" if _web_action_authorization_available() else "read-only",
        "live": runtime_state in ("running", "unknown"),
        "runtime_state": runtime_state,
        "state_dir": str(state_dir),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seq": _line_count(events_path) if events_path.exists() else 0,
        "providers": providers,
        "sessions": {
            "count": len(_role_session_ids(state_dir)),
            "tmux_session": getattr(config.session, "tmux_session", "")
            if config is not None else "",
            "tmux_layout": getattr(config.session, "tmux_layout", "")
            if config is not None else "",
        },
        "workdirs": {
            "enabled": bool(config.runtime.workdirs.enabled)
            if config is not None else False,
            "mode": config.runtime.workdirs.mode if config is not None else "",
            "root": config.runtime.workdirs.root if config is not None else "",
        },
        "git": {
            "writer_branch_prefix": config.runtime.git.writer_branch_prefix
            if config is not None else "worker",
            "task_ref_prefix": config.runtime.git.task_ref_prefix
            if config is not None else "task",
            "candidate_branch_prefix": config.runtime.git.candidate_branch_prefix
            if config is not None else "candidate",
        },
        "actions": {
            "mutation_enabled": _web_action_authorization_available(),
            "mutation_mode": _web_mutation_mode(),
            "allowed": sorted(_ALLOWED_WEB_ACTIONS),
            "requires_token": web_session["mode"] == "token_required",
        },
        "web_session": web_session,
        "agent_surface": agent_surface,
        "resources": resources,
        "last_known_good": {
            "exists": (state_dir / "config" / "last-known-good.yaml").exists(),
            "validation": redact_obj(validation_report),
        },
    }


def _web_session_projection(web_session_token: str | None = None) -> dict:
    from zf.integrations.controller.access import request_authority
    authority = request_authority.get()
    if authority is not None:
        return {
            "mode": "controller_session" if authority else "read_only", "controller_managed": True,
            "unlocked": authority, "actions_enabled": authority, "expires_at": None,
            "requires_token": False, "token_fallback_enabled": False,
        }
    grant = current_grant.get()
    if grant is not None:
        return {"mode": "local_account" if grant.writable else "read_only",
                "local_account": True, "username": LocalAccount.username, "unlocked": True, "actions_enabled": grant.writable,
                "expires_at": None, "requires_token": False, "token_fallback_enabled": False}
    trusted = os.environ.get("ZF_WEB_TRUSTED_SESSION", "").strip().lower()
    if trusted in {"1", "true", "yes", "local_trusted"}:
        return {
            "mode": "local_trusted",
            "unlocked": True,
            "actions_enabled": True,
            "expires_at": None,
            "requires_token": False,
            "token_fallback_enabled": _web_action_token_configured(),
        }
    if _web_passcode_configured():
        expires_at = _web_session_expires_at(web_session_token)
        unlocked = expires_at is not None
        return {
            "mode": "remote_passcode",
            "unlocked": unlocked,
            "actions_enabled": unlocked,
            "expires_at": expires_at,
            "requires_token": False,
            "token_fallback_enabled": _web_action_token_configured(),
        }
    if _web_action_token_configured():
        return {
            "mode": "token_required",
            "unlocked": False,
            "actions_enabled": False,
            "expires_at": None,
            "requires_token": True,
            "token_fallback_enabled": True,
        }
    return {
        "mode": "read_only",
        "unlocked": False,
        "actions_enabled": False,
        "expires_at": None,
        "requires_token": False,
        "token_fallback_enabled": False,
    }


def _operator_agent_surface(
    state_dir: Path,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
    *,
    include_details: bool = True,
) -> dict:
    project_root = _resolve_project_root_for_state(state_dir, project_root)
    from zf.integrations.controller.cpa_client import model_clients
    session_path = state_dir / "operator" / "kanban-agent.json"
    session = _read_json_file(session_path)
    if not isinstance(session, dict):
        session = {}
    runtime_session = _operator_session_status(
        state_dir,
        project_root=project_root,
    )
    runtime_has_process = runtime_session.get("status") not in {"idle"} or bool(runtime_session.get("alive"))
    if runtime_has_process:
        merged = dict(session)
        merged.update(runtime_session)
        session = merged
    configured_backend = _canonical_operator_backend(
        os.environ.get("ZF_KANBAN_AGENT_BACKEND", "")
        or getattr(getattr(config, "orchestrator", None), "backend", "")
    )
    default_backend = _default_operator_backend(configured_backend)
    backend = _canonical_operator_backend(session.get("backend")) or default_backend
    backends = _operator_backend_options(configured_backend=configured_backend)
    context_task_id = str(session.get("context_task_id") or session.get("task_id") or "")
    status = str(session.get("status") or "active")
    if (
        status == "active"
        and session.get("terminal_backed")
        and not session.get("alive")
        and not runtime_has_process
    ):
        status = "detached"
    last_event_seq = _line_count(state_dir / "events.jsonl")
    operator_workdir = Path(str(session.get("workdir") or (state_dir / "operator" / "workdir")))
    shared_context = {} if not include_details else kanban_agent_shared_context(
        project_root=project_root,
        state_dir=state_dir,
        operator_workdir=operator_workdir,
    )
    skills_available = {} if not include_details else _operator_skills_available(
        state_dir,
        config=config,
        project_root=project_root,
    )
    descriptor = dict(session.get("descriptor") or {})
    descriptor.update({
        "scope": "project",
        "task_id": "",
        "context_task_id": context_task_id,
        "backend": backend,
    })
    project_session_id = _operator_session_id(
        state_dir,
        backend=backend,
        scope="project",
        task_id="",
    )
    session_id = str(session.get("session_id") or project_session_id)
    if ":task:" in session_id:
        session_id = project_session_id
    return {
        "id": "kanban-agent",
        "session_id": session_id,
        "status": status,
        "scope": "project",
        "task_id": "",
        "context_task_id": context_task_id,
        "backend": backend,
        "configured_backend": configured_backend or "",
        "model_clients": model_clients(),
        "default_backend": default_backend,
        "backends": backends,
        "permission_profile": KANBAN_AGENT_DEFAULT_PERMISSION_PROFILE,
        "permission_profiles": list(KANBAN_AGENT_PERMISSION_PROFILES),
        "descriptor": descriptor,
        "profile": "operator",
        "terminal_backed": bool(session.get("terminal_backed")) or backend in {
            "deterministic",
            "claude-code",
            "claude",
            "codex",
        },
        "delivery": str(session.get("delivery") or "projection_and_actions"),
        "capabilities": list(KANBAN_AGENT_CAPABILITIES),
        "allowed_actions": list(KANBAN_AGENT_ALLOWED_ACTIONS),
        "forbidden": list(KANBAN_AGENT_FORBIDDEN_CAPABILITIES),
        "forbidden_capabilities": list(KANBAN_AGENT_FORBIDDEN_CAPABILITIES),
        "boundary": kanban_agent_boundary(),
        "status_model": kanban_agent_status_model(),
        "evidence_model": kanban_agent_evidence_model(),
        "shared_context": shared_context,
        "skills_available": skills_available,
        "last_event_seq": last_event_seq,
        "started_at": str(session.get("started_at") or ""),
        "alive": bool(session.get("alive", False)),
        "output_seq": int(session.get("output_seq") or 0),
        "state_dir": str(state_dir),
        "shared_project_workdir": str(project_root),
        "operator_workdir": str(operator_workdir),
        "workdir": str(operator_workdir),
        "transcript_path": str(session.get("transcript_path") or (state_dir / "operator" / "kanban-agent.log")),
    }






















def _operator_session_manager(
    state_dir: Path,
    *,
    project_root: Path,
) -> OperatorSessionManager:
    key = str(Path(state_dir).resolve())
    manager = _OPERATOR_MANAGERS.get(key)
    if manager is None:
        manager = OperatorSessionManager(
            state_dir=Path(state_dir).resolve(),
            project_root=Path(project_root).resolve(),
        )
        _OPERATOR_MANAGERS[key] = manager
    return manager


def _operator_session_status(state_dir: Path, *, project_root: Path) -> dict:
    manager = _operator_session_manager(state_dir, project_root=project_root)
    live = manager.status()
    persisted = _read_json_file(state_dir / "operator" / "kanban-agent.json")
    if live.get("status") == "idle" and persisted:
        merged = dict(persisted)
        context_task_id = str(merged.get("context_task_id") or merged.get("task_id") or "")
        merged["scope"] = "project"
        merged["task_id"] = ""
        merged["context_task_id"] = context_task_id
        merged["session_id"] = _operator_session_id(
            state_dir,
            backend=str(merged.get("backend") or "deterministic"),
            scope="project",
            task_id="",
        )
        merged["alive"] = False
        merged["runtime_status"] = "idle"
        merged.setdefault("transcript_path", str(state_dir / "operator" / "kanban-agent.log"))
        merged.setdefault("workdir", str(state_dir / "operator" / "workdir"))
        operator_workdir = Path(str(merged.get("workdir") or (state_dir / "operator" / "workdir")))
        merged.setdefault("operator_workdir", str(operator_workdir))
        merged.setdefault("shared_project_workdir", str(project_root))
        merged.setdefault("state_dir", str(state_dir))
        merged.setdefault("shared_context", kanban_agent_shared_context(
            project_root=project_root,
            state_dir=state_dir,
            operator_workdir=operator_workdir,
        ))
        merged.setdefault("allowed_actions", list(KANBAN_AGENT_ALLOWED_ACTIONS))
        merged.setdefault("forbidden_capabilities", list(KANBAN_AGENT_FORBIDDEN_CAPABILITIES))
        merged.setdefault("boundary", kanban_agent_boundary())
        merged.setdefault("status_model", kanban_agent_status_model())
        merged.setdefault("evidence_model", kanban_agent_evidence_model())
        return redact_obj(merged)
    return redact_obj(live)


def _operator_input(
    state_dir: Path,
    *,
    project_root: Path,
    project_id: str | None = None,
    text: str,
    authorization: str | None = None,
    x_zf_web_token: str | None = None,
    web_session_token: str | None = None,
    config: ZfConfig | None = None,
) -> dict:
    manager = _operator_session_manager(state_dir, project_root=project_root)
    parsed_action = _operator_action_command(text)
    if parsed_action is not None:
        if not parsed_action.get("ok"):
            manager.append_system(
                f"$ {text.strip()}\naction helper failed: {parsed_action['reason']}\n",
            )
            return {
                "ok": False,
                "status": "invalid_action_command",
                "reason": parsed_action["reason"],
                "session": _operator_session_status(state_dir, project_root=project_root),
            }
        action_name = str(parsed_action["action"])
        action_payload = parsed_action["payload"]
        if project_id:
            action_payload = dict(action_payload)
            action_payload["project_id"] = project_id
        result = _web_action(
            state_dir,
            action_name,
            payload=action_payload,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            web_session_token=web_session_token,
            x_idempotency_key=f"operator-{action_name}-{time.time_ns()}",
            config=config,
            project_root=project_root,
            project_id=project_id,
            legacy_route=not bool(project_id),
            source_session_id="kanban-agent:project",
        )
        status_code = int(result.pop("_status_code", 200))
        redacted = redact_obj(result)
        manager.append_system(
            "$ "
            + text.strip()
            + "\n"
            + "action "
            + action_name
            + " => "
            + json.dumps(redacted, ensure_ascii=False, sort_keys=True)
            + "\n",
        )
        writer = EventWriter(event_log_from_project(state_dir))
        event = writer.emit(
            "operator.action.completed" if result.get("ok") else "operator.action.failed",
            actor="web",
            payload={
                "session_id": "kanban-agent:project",
                "action": action_name,
                "status": result.get("status", ""),
                "status_code": status_code,
                "task_id": result.get("task_id", ""),
                "fanout_id": result.get("fanout_id", ""),
            },
        )
        return {
            **redacted,
            "status_code": status_code,
            "event_id": event.id,
            "session": _operator_session_status(state_dir, project_root=project_root),
        }

    result = manager.write(text)
    writer = EventWriter(event_log_from_project(state_dir))
    event_type = "operator.input.submitted" if result.get("ok") else "operator.input.failed"
    event = writer.emit(
        event_type,
        actor="web",
        payload={
            "session_id": "kanban-agent:project",
            "status": result.get("status", ""),
            "bytes": result.get("bytes", 0),
            "reason": result.get("reason", ""),
        },
    )
    return {
        **redact_obj(result),
        "event_id": event.id,
        "session": _operator_session_status(state_dir, project_root=project_root),
    }




def _operator_stop(state_dir: Path, *, project_root: Path, reason: str) -> dict:
    manager = _operator_session_manager(state_dir, project_root=project_root)
    session = manager.stop(reason=reason)
    session_path = state_dir / "operator" / "kanban-agent.json"
    atomic_write_text(
        session_path,
        json.dumps(redact_obj(session), ensure_ascii=False, indent=2) + "\n",
    )
    writer = EventWriter(event_log_from_project(state_dir))
    event = writer.emit(
        "operator.session.stopped",
        actor="web",
        payload={
            "session_id": "kanban-agent:project",
            "reason": reason,
            "session": redact_obj(session),
        },
    )
    return {
        "ok": True,
        "status": "stopped",
        "reason": reason,
        "event_id": event.id,
        "session": redact_obj(session),
    }












def _web_action(
    state_dir: Path,
    action_name: str,
    *,
    payload: dict,
    authorization: str | None,
    x_zf_web_token: str | None,
    web_session_token: str | None = None,
    x_idempotency_key: str | None = None,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
    project_id: str | None = None,
    legacy_route: bool = False,
    source_session_id: str = "",
) -> dict:
    if action_name not in _ALLOWED_WEB_ACTIONS:
        return {
            "_status_code": 404,
            "ok": False,
            "status": "unknown_action",
            "action": action_name,
            "reason": "action is not in the web action allowlist",
        }

    auth_error = _web_mutation_auth_error(action_name, authorization=authorization,
        x_zf_web_token=x_zf_web_token, web_session_token=web_session_token)
    if auth_error is not None:
        return auth_error
    from zf.web.run_workflow_command import workflow_command
    text_request = payload.get("text_only", False) is not False
    if text_request and action_name != "chat-orchestrator":
        return {"_status_code": 400, "ok": False, "reason": "Text only requires direct Main Agent chat."}
    try:
        command = None if text_request else workflow_command(action_name, payload)
    except ValueError as exc:
        return {"_status_code": 422, "ok": False, "status": "invalid_payload", "reason": str(exc)}
    if command is not None:
        prepared, replay_key = command
        return _web_action(state_dir, "workflow-request", payload=prepared, authorization=authorization,
                           x_zf_web_token=x_zf_web_token, web_session_token=web_session_token,
                           x_idempotency_key=x_idempotency_key or replay_key, config=config,
                           project_root=project_root, project_id=project_id, legacy_route=legacy_route,
                           source_session_id=source_session_id)
    configured_token = os.environ.get("ZF_WEB_ACTION_TOKEN", "")
    supplied = x_zf_web_token or _bearer_token(authorization)
    token_ok = bool(configured_token and supplied and secrets.compare_digest(supplied, configured_token))
    if action_name in PROVIDER_ACTIONS:
        return handle_provider_action(state_dir, config, action_name, payload, scoped=bool(project_id and not legacy_route),
                                      authenticated=token_ok or _web_session_token_valid(web_session_token))
    if action_name in {"task-host-assist", "candidate-continue", "child-rebuild"} and not token_ok:
        return {"_status_code": 403, "ok": False, "status": "unauthorized",
                "reason": f"{action_name} requires the explicit operator action token"}

    if legacy_route and project_root is not None:
        config = _resolve_api_project("default", default_project_id=project_id or "default",
            default_state_dir=state_dir, default_config=config, default_project_root=project_root,
            require_initialized=False).config
    canonical_action = _canonical_action(action_name)
    request_payload, idempotency_key = _action_request_identity(payload, idempotency_key=x_idempotency_key)
    if (legacy_route and canonical_action == "chat-orchestrator" and request_payload.get("task_id")
            and (request_payload.get("thread_key") or request_payload.get("thread_id")) == f"task:{request_payload['task_id']}"
            and request_payload.get("project_id") not in (None, "", "default", project_id)):
        return {"_status_code": 422, "ok": False, "status": "project_mismatch", "reason": "Task chat requires the routed project"}
    if canonical_action == "child-rebuild":
        from zf.web.operator_contract import require_reader_retry_identity
        if error := require_reader_retry_identity(request_payload, idempotency_key):
            return error
    if canonical_action.startswith("workflow-"):
        request_payload = _action_payload(payload, preserve_request_id=True)
    payload_hash = _payload_hash(request_payload)
    if idempotency_key:
        idempotency_state = _reserve_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
        )
        status = idempotency_state.get("status")
        if status == "replayed":
            response = dict(idempotency_state.get("response") or {})
            response["idempotency"] = {
                "key": idempotency_key,
                "status": "replayed",
            }
            return response
        if status == "pending":
            return {
                "_status_code": 202,
                "ok": True,
                "status": "duplicate_pending",
                "action": canonical_action,
                "requested_action": action_name,
                "reason": "idempotent request is already pending",
                "idempotency": {
                    "key": idempotency_key,
                    "status": "pending",
                },
            }
        if status == "conflict":
            writer = EventWriter(event_log_from_project(state_dir, config=config))
            writer.emit(
                "runtime.action.rejected",
                actor="web",
                task_id=_task_id_from_payload(payload),
                payload={
                    "action": canonical_action,
                    "requested_action": action_name,
                    "idempotency_key": idempotency_key,
                    "reason": "idempotency key already used with a different action or payload",
                },
            )
            return {
                "_status_code": 409,
                "ok": False,
                "status": "idempotency_key_conflict",
                "action": canonical_action,
                "requested_action": action_name,
                "reason": "idempotency key already used with a different action or payload",
                "idempotency": {
                    "key": idempotency_key,
                    "status": "conflict",
                },
            }

    writer = EventWriter(event_log_from_project(state_dir, config=config))
    requested = writer.emit(
        "web.action.requested",
        actor="web",
        task_id=_task_id_from_payload(payload),
        payload={
            "action": canonical_action,
            "requested_action": action_name,
            "idempotency_key": idempotency_key,
            "project_id": project_id or "",
            "legacy_route": legacy_route,
            "source_session_id": source_session_id,
            "request": redact_obj(request_payload),
        },
    )
    validation_error = _validate_action_payload(
        canonical_action,
        request_payload,
        config=config,
    )
    if validation_error:
        writer.emit(
            "runtime.action.rejected",
            actor="web",
            task_id=_task_id_from_payload(payload),
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                "action": canonical_action,
                "requested_action": action_name,
                "project_id": project_id or "",
                "legacy_route": legacy_route,
                "reason": validation_error,
            },
        )
        response = {
            "_status_code": 422,
            "ok": False,
            "status": "invalid_payload",
            "action": canonical_action,
            "requested_action": action_name,
            "reason": validation_error,
        }
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    writer.emit(
        "runtime.action.accepted",
        actor="web",
        task_id=_task_id_from_payload(payload),
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "action": canonical_action,
            "requested_action": action_name,
            "idempotency_key": idempotency_key,
            "project_id": project_id or "",
            "legacy_route": legacy_route,
        },
    )

    if canonical_action == "ship-candidate":
        try:
            from zf.runtime.ship import ShipService

            service = ShipService(
                state_dir=state_dir,
                project_root=_resolve_project_root_for_state(state_dir, project_root),
                config=config or ZfConfig(),
                event_log=event_log_from_project(state_dir, config=config),
            )
            result = service.ship(
                target_ref=str(
                    request_payload.get("target_ref")
                    or request_payload.get("candidate_ref")
                    or ""
                ),
                pdd_id=str(payload.get("pdd_id") or payload.get("candidate_id") or ""),
                task_id=str(payload.get("task_id") or ""),
                event_writer=writer,
                causation_id=requested.id,
                correlation_id=requested.correlation_id,
            )
        except Exception as exc:
            writer.emit(
                "runtime.action.failed",
                actor="web",
                task_id=_task_id_from_payload(payload),
                causation_id=requested.id,
                correlation_id=requested.correlation_id,
                payload={
                    "action": canonical_action,
                    "requested_action": action_name,
                    "reason": str(exc),
                },
            )
            writer.emit(
                "web.action.failed",
                actor="web",
                task_id=_task_id_from_payload(payload),
                causation_id=requested.id,
                correlation_id=requested.correlation_id,
                payload={
                    "action": canonical_action,
                    "requested_action": action_name,
                    "reason": str(exc),
                },
            )
            response = {
                "_status_code": 500,
                "ok": False,
                "status": "failed",
                "action": canonical_action,
                "requested_action": action_name,
                "reason": str(exc),
            }
            _complete_idempotency_key(
                state_dir,
                key=idempotency_key,
                action=canonical_action,
                payload_hash=payload_hash,
                response=response,
            )
            return response
        if result.ok:
            writer.emit(
                "runtime.action.completed",
                actor="web",
                task_id=_task_id_from_payload(payload),
                causation_id=requested.id,
                correlation_id=requested.correlation_id,
                payload={
                    "action": canonical_action,
                    "requested_action": action_name,
                    "status": result.status,
                    "result": redact_obj(result.payload),
                },
            )
            writer.emit(
                "web.action.completed",
                actor="web",
                task_id=_task_id_from_payload(payload),
                causation_id=requested.id,
                correlation_id=requested.correlation_id,
                payload={
                    "action": canonical_action,
                    "requested_action": action_name,
                    "result": redact_obj(result.payload),
                },
            )
            response = {
                "ok": True,
                "status": result.status,
                "action": canonical_action,
                "requested_action": action_name,
                "result": redact_obj(result.payload),
            }
            _complete_idempotency_key(
                state_dir,
                key=idempotency_key,
                action=canonical_action,
                payload_hash=payload_hash,
                response=response,
            )
            return response
        writer.emit(
            "runtime.action.failed",
            actor="web",
            task_id=_task_id_from_payload(payload),
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                "action": canonical_action,
                "requested_action": action_name,
                "reason": result.status,
                "result": redact_obj(result.payload),
            },
        )
        writer.emit(
            "web.action.failed",
            actor="web",
            task_id=_task_id_from_payload(payload),
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                "action": canonical_action,
                "requested_action": action_name,
                "reason": result.status,
                "result": redact_obj(result.payload),
            },
        )
        response = {
            "_status_code": 409,
            "ok": False,
            "status": result.status,
            "action": canonical_action,
            "requested_action": action_name,
            "reason": "ship blocked: " + "; ".join(
                str(blocker)
                for blocker in result.payload.get("blockers", []) or [result.status]
            ),
            "result": redact_obj(result.payload),
            "blockers": list(result.payload.get("blockers", []) or []),
        }
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "chat-orchestrator":
        chat_payload = dict(request_payload)
        if project_id and not str(chat_payload.get("project_id") or "").strip():
            chat_payload["project_id"] = project_id
        response = _handle_chat_orchestrator(
            state_dir,
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=chat_payload,
            project_root=project_root,
            config=config,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action in {
        "provider-dev-chat-start",
        "provider-dev-chat-send",
        "provider-dev-chat-stop",
    }:
        response = handle_provider_dev_chat(
            state_dir,
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            project_root=project_root,
            project_id=project_id or "",
            config=config,
            chat_handler=_handle_chat_orchestrator,
            backend_available=_operator_backend_command_available,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "agent-session-cancel":
        response = handle_agent_session_cancel(
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            project_id=project_id or "",
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "start-collaboration":
        response = _handle_start_collaboration(
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action in {"candidate-recovery-decision", "request-fanout", "replan-approve", "replan-defer", "replan-reject", "plan-approve", "plan-reject"}:
        response = ControlledActionService(
            state_dir,
            writer,
            config=config,
            project_root=project_root,
            actor="web", source="kanban-agent", surface="web",
        ).execute(
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            requested=requested,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action in _HUMAN_DECISION_ACTIONS:
        from zf.web.human_decision_action import submit_human_decision

        response = submit_human_decision(
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            project_id=project_id or "",
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action in {
        "channel-create",
        "channel-create-from-template",
        "channel-create-and-start",
        "channel-discussion-start",
        "channel-set-leader",
        "channel-post-message",
        "channel-invite-member",
        "channel-update-member-permission",
        "channel-remove-member",
        "channel-delete",
        "channel-clear-history",
        "channel-synthesis",
        "channel-synthesis-request",
        "channel-question-resolve", "channel-consensus-confirm",
        "channel-consensus-block",
        "channel-drain-replies",
        "channel-mark-read",
        "channel-pin-message",
        "channel-handoff",
        "channel-discussion-mode",
        "channel-owner-report", "channel-prd-evaluate",
        "workflow-invoke",
        "research-start",
        "research-adopt",
        "kanban-plan-apply",
    }:
        response = ControlledActionService(
            state_dir,
            writer,
            config=config,
            project_root=project_root,
            actor="web",
            source="channel",
            surface="web",
        ).execute(
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            requested=requested,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "start-operator-session":
        response = _handle_start_operator_session(
            state_dir,
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            config=config,
            project_root=project_root,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action in {"worker-reply", "worker-respawn", "worker-drain"}:
        response = _handle_worker_runtime_action(
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "assignment-propose":
        response = _handle_assignment_propose(
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            project_id=project_id or "",
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "automation-run":
        response = ControlledActionService(
            state_dir,
            writer,
            config=config,
            project_root=project_root,
            actor="web",
            source="automation",
            surface="web",
        ).execute(
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            requested=requested,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "maintenance-prepare":
        response = ControlledActionService(
            state_dir,
            writer,
            config=config,
            project_root=project_root,
            actor="web",
            source="maintenance",
            surface="web",
        ).execute(
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            requested=requested,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action in {
        "inbox-item-read",
        "inbox-all-read",
        "attention-ack",
        "attention-snooze",
        "attention-resolve",
        "attention-feedback",
        "attention-escalate",
    }:
        response = ControlledActionService(
            state_dir,
            writer,
            config=config,
            project_root=project_root,
            actor="web",
            source="attention",
            surface="web",
        ).execute(
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            requested=requested,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action in PROJECT_OPERATOR_CONTROLLED_ACTIONS or canonical_action in (
        "create-task", "kanban-proposal-dismiss",
    ):
        if project_root and canonical_action in {"workflow-submit", "workflow-start", "task-workflow-start"}:
            from zf.web.chat_environment import handoff_chat_environment
            handoff_chat_environment(project_root, config)
        response = ControlledActionService(
            state_dir,
            writer,
            config=config,
            project_root=project_root,
            actor="web",
            source="kanban-agent",
            surface="web",
        ).execute(
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            requested=requested,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action in ("capture-regression-case", "replay-regression-case"):
        response = ControlledActionService(
            state_dir,
            writer,
            config=config,
            project_root=project_root,
            actor="web",
            source="kanban-agent",
            surface="web",
        ).execute(
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            requested=requested,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "update-task":
        response = ControlledActionService(
            state_dir,
            writer,
            config=config,
            project_root=project_root,
            actor="web",
            source="kanban-agent",
            surface="web",
        ).execute(
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
            requested=requested,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "decompose-feature":
        response = _handle_decompose_feature(
            state_dir,
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "link-evidence":
        response = _handle_link_evidence(
            state_dir,
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    if canonical_action == "archive-task":
        response = _handle_archive_task(
            state_dir,
            writer,
            requested=requested,
            action=canonical_action,
            requested_action=action_name,
            payload=request_payload,
        )
        _complete_idempotency_key(
            state_dir,
            key=idempotency_key,
            action=canonical_action,
            payload_hash=payload_hash,
            response=response,
        )
        return response

    writer.emit(
        "runtime.action.failed",
        actor="web",
        task_id=_task_id_from_payload(payload),
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "action": canonical_action,
            "requested_action": action_name,
            "reason": "kernel action path not wired yet",
        },
    )
    writer.emit(
        "web.action.failed",
        actor="web",
        task_id=_task_id_from_payload(payload),
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "action": canonical_action,
            "requested_action": action_name,
            "reason": "kernel action path not wired yet",
        },
    )
    response = {
        "_status_code": 501,
        "ok": False,
        "status": "not_implemented",
        "action": canonical_action,
        "requested_action": action_name,
        "reason": "controlled action accepted at the Web boundary but no deterministic kernel service is wired for it yet",
    }
    _complete_idempotency_key(
        state_dir,
        key=idempotency_key,
        action=canonical_action,
        payload_hash=payload_hash,
        response=response,
    )
    return response


def _canonical_action(action_name: str) -> str:
    return _CANONICAL_ACTIONS.get(action_name, action_name)


def _validate_action_payload(
    action: str,
    payload: dict,
    *,
    config: ZfConfig | None = None,
) -> str:
    if action == "channel-profile-register":
        from zf.runtime.channel_profile_registration import validate_registration_payload
        return validate_registration_payload(payload)
    collaboration_error = validate_collaboration_action_payload(
        action,
        payload,
    )
    if collaboration_error:
        return collaboration_error
    if action in {
        "dispatch-task",
        "request-verify",
        "rerun-task",
        "request-review",
        "mark-blocked",
    } and not str(payload.get("task_id") or ""):
        return "task_id is required"
    if action == "chat-orchestrator":
        if plan_error := plan_runtime.validate_chat_plan_payload(payload):
            return plan_error
        backend = str(payload.get("backend") or "").strip()
        if backend:
            from zf.core.config.provider_registry import canonical_headless_backend_id

            if backend != "deterministic" and not canonical_headless_backend_id(backend):
                return "backend must be deterministic or a supported headless provider"
    if action in _HUMAN_DECISION_ACTIONS:
        if not str(payload.get("decision_token") or payload.get("approval_ref") or "").strip():
            return "decision_token is required"
    if action == "agent-session-cancel":
        if not str(payload.get("run_id") or payload.get("turn_id") or "").strip():
            return "run_id is required"
        if not str(payload.get("thread_id") or payload.get("thread_key") or "").strip():
            return "thread_id is required"
    if action == "start-collaboration" and not (
        str(payload.get("intent") or "").strip()
        or str(payload.get("message") or "").strip()
    ):
        return "intent or message is required"
    if action == "request-fanout":
        stage_id = str(payload.get("stage_id") or "")
        if not stage_id:
            return "stage_id is required"
        stage = _workflow_stage(config, stage_id)
        if stage is None:
            return f"fanout stage {stage_id!r} is not declared in zf.yaml"
        if not str(stage.topology or "").startswith("fanout_"):
            return f"workflow stage {stage_id!r} is not a fanout topology"
    if action == "channel-post-message":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
        refs = payload.get("refs") if isinstance(payload.get("refs"), dict) else {}
        attachments = refs.get("attachments") if isinstance(refs.get("attachments"), list) else []
        if (
            not str(payload.get("text") or payload.get("message") or "").strip()
            and not attachments
        ):
            return "text or attachment is required"
    if action == "channel-create":
        if not str(payload.get("name") or payload.get("channel_name") or "").strip():
            return "name is required"
    if action == "channel-invite-member":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
        if not str(payload.get("member_id") or "").strip():
            return "member_id is required"
        contract_error = validate_channel_member_contract(payload)
        if contract_error:
            return contract_error
    if action == "channel-update-member-permission":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
        if not str(payload.get("member_id") or "").strip():
            return "member_id is required"
        if "model" not in payload and not str(payload.get("permission_profile") or "").strip():
            return "permission_profile is required"
        contract_error = validate_channel_member_contract(payload)
        if contract_error:
            return contract_error
    if action == "channel-set-leader":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
        if payload.get("expected_revision") is None:
            return "expected_revision is required"
    if action == "channel-remove-member":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
        if not str(payload.get("member_id") or "").strip():
            return "member_id is required"
    if action in {
        "channel-delete",
        "channel-clear-history",
        "channel-mark-read",
        "channel-pin-message",
    }:
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
    if action == "channel-pin-message" and not str(
        payload.get("message_id") or ""
    ).strip():
        return "message_id is required"
    if action == "channel-synthesis":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
        if not str(payload.get("decision") or "").strip():
            return "decision is required"
        if not str(payload.get("summary") or "").strip():
            return "summary is required"
    if action == "channel-synthesis-request":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
    if action == "workflow-invoke":
        if not str(payload.get("task_id") or "").strip():
            return "task_id is required"
        pattern_id = str(payload.get("pattern_id") or "").strip()
        if not pattern_id:
            return "pattern_id is required"
        stage = _workflow_stage(config, pattern_id)
        if stage is None:
            return f"execution pattern {pattern_id!r} is not declared in zf.yaml"
    if action == "assignment-propose":
        if not str(payload.get("task_id") or "").strip():
            return "task_id is required"
        assignee_type = str(payload.get("assignee_type") or "").strip().lower()
        if assignee_type and assignee_type not in {"agent", "squad"}:
            return "assignee_type must be agent or squad"
        if not (
            str(payload.get("role") or payload.get("assigned_to") or "").strip()
            or str(payload.get("assignee_id") or "").strip()
            or str(payload.get("backend") or "").strip()
            or str(payload.get("channel_id") or "").strip()
            or str(payload.get("supervisor") or "").strip()
        ):
            return "role, assignee_id, backend, channel_id, or supervisor is required"
    if action == "automation-run":
        automation_id = str(payload.get("automation_id") or payload.get("id") or "").strip()
        if not automation_id:
            return "automation_id is required"
        if automation_id not in AUTOMATIONS:
            return "automation_id must be one of " + ", ".join(AUTOMATIONS)
        trigger = str(payload.get("trigger") or "").strip()
        if trigger and trigger not in {"manual", "schedule", "event-window", "webhook"}:
            return "trigger must be one of event-window, manual, schedule, webhook"
    if action == "maintenance-prepare":
        if not str(payload.get("trigger_id") or payload.get("trigger") or payload.get("proposal_id") or "").strip():
            return "trigger_id is required"
        if (
            payload.get("checkpoint")
            or payload.get("create_checkpoint")
            or payload.get("checkpoint_required")
        ) and not str(payload.get("task_id") or "").strip():
            return "task_id is required when checkpoint is requested"
    if action in {
        "inbox-item-read",
        "inbox-all-read",
    }:
        if action == "inbox-item-read" and not str(payload.get("item_id") or "").strip():
            return "item_id is required"
    if action in {
        "attention-ack",
        "attention-snooze",
        "attention-resolve",
        "attention-feedback",
        "attention-escalate",
    }:
        if not str(payload.get("attention_id") or payload.get("fingerprint") or "").strip():
            return "attention_id or fingerprint is required"
        if action == "attention-snooze" and not str(payload.get("snooze_until") or "").strip():
            return "snooze_until is required"
    if action == "operator-intent-create":
        if not (
            str(payload.get("objective") or "").strip()
            or str(payload.get("message") or "").strip()
            or str(payload.get("text") or "").strip()
        ):
            return "objective or message is required"
    if action in {"operator-intent-approve", "operator-intent-reject"}:
        if not str(payload.get("intent_id") or "").strip():
            return "intent_id is required"
    if action in {"replan-approve", "replan-defer", "replan-reject"}:
        if not str(payload.get("proposal_ref") or payload.get("artifact_ref") or "").strip():
            return "proposal_ref is required"
        if not str(payload.get("eval_ref") or payload.get("eval_id") or "").strip():
            return "eval_ref is required"
    if action == "workflow-batch-resume":
        if not str(payload.get("checkpoint_id") or "").strip():
            return "checkpoint_id is required"
        if not str(payload.get("safe_resume_action") or "").strip():
            return "safe_resume_action is required"
        if (
            str(payload.get("safe_resume_action") or "").strip() == "trigger_rework"
            and not bool(payload.get("mutating_resume_supported"))
        ):
            return "trigger_rework requires explicit mutating_resume_supported"
    if action == "candidate-rework-apply":
        rework_action = str(payload.get("candidate_rework_action") or "").strip()
        if rework_action not in {"retrigger", "replan", "escalate"}:
            return "candidate_rework_action must be retrigger, replan, or escalate"
        if not str(payload.get("checkpoint_id") or "").strip():
            return "checkpoint_id is required"
        if not str(payload.get("pdd_id") or "").strip():
            return "pdd_id is required"
        if not str(payload.get("source_event_id") or "").strip():
            return "source_event_id is required"
        if rework_action == "retrigger":
            for key in ("task_map_ref", "source_commit", "candidate_base_commit"):
                if not str(payload.get(key) or "").strip():
                    return f"{key} is required"
    if action == "idea-to-product":
        if not (
            str(payload.get("objective") or "").strip()
            or str(payload.get("message") or "").strip()
            or str(payload.get("title") or "").strip()
        ):
            return "objective or message is required"
    if action in {"provider-dev-chat-start", "provider-dev-chat-send"}:
        if not (
            str(payload.get("message") or "").strip()
            or str(payload.get("objective") or "").strip()
        ):
            return "message or objective is required"
    if action == "workflow-config-propose":
        if not (
            str(payload.get("objective") or "").strip()
            or str(payload.get("message") or "").strip()
            or str(payload.get("patch_ref") or "").strip()
        ):
            return "objective, message, or patch_ref is required"
    if action == "workflow-config-validate":
        if not (
            str(payload.get("proposal_id") or "").strip()
            or str(payload.get("patch_ref") or "").strip()
        ):
            return "proposal_id or patch_ref is required"
    if action == "workflow-config-apply":
        if not str(payload.get("patch_ref") or "").strip() and not isinstance(
            payload.get("proposal_ref"), dict
        ):
            return "patch_ref or proposal_ref is required"
        if not str(payload.get("validation_result_ref") or "").strip() and not isinstance(
            payload.get("validation_result_ref"), dict
        ):
            return "validation_result_ref is required"
    if action == "channel-drain-replies":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
    if action == "channel-handoff":
        for key in ("channel_id", "message_id", "member_id", "target_member_id", "reason"):
            if not str(payload.get(key) or "").strip():
                return f"{key} is required"
    if action == "channel-discussion-mode":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
        mode = str(payload.get("mode") or "").strip()
        if mode not in _CHANNEL_DISCUSSION_MODES:
            return "mode must be one of " + ", ".join(sorted(_CHANNEL_DISCUSSION_MODES))
    if action == "channel-owner-report":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
    if action == "start-operator-session":
        backend = str(payload.get("backend") or "").strip()
        if backend and backend not in {"deterministic", "codex", "claude", "claude-code"}:
            return "backend must be deterministic, codex, claude, or claude-code"
    if action == "create-task":
        return default_validate_payload(action, payload)
    if action == "update-task" and not str(payload.get("task_id") or "").strip():
        return "task_id is required"
    if action == "archive-task" and not str(payload.get("task_id") or "").strip():
        return "task_id is required"
    if action == "decompose-feature":
        titles = payload.get("tasks") or payload.get("titles")
        if not isinstance(titles, list) or not any(str(item).strip() for item in titles):
            return "tasks must contain at least one title"
    if action == "link-evidence" and not str(payload.get("task_id") or "").strip():
        return "task_id is required"
    if action in {"worker-reply", "worker-respawn", "worker-drain"}:
        instance_id = str(
            payload.get("instance_id")
            or payload.get("worker")
            or payload.get("role")
            or ""
        ).strip()
        if not instance_id:
            return "instance_id is required"
    if action == "worker-reply" and not str(
        payload.get("message") or payload.get("text") or ""
    ).strip():
        return "message is required"
    return ""


def _handle_worker_runtime_action(
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
) -> dict:
    task_id = _task_id_from_payload(payload)
    instance_id = str(
        payload.get("instance_id")
        or payload.get("worker")
        or payload.get("role")
        or ""
    ).strip()
    event_type = {
        "worker-reply": "worker.reply.requested",
        "worker-respawn": "worker.respawn.requested",
        "worker-drain": "worker.drain.requested",
    }[action]
    worker_event = writer.emit(
        event_type,
        actor="web",
        task_id=task_id,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "instance_id": instance_id,
            "task_id": task_id or "",
            "request": redact_obj(payload),
            **(
                {
                    **reply_operation_fields(payload),
                    "message": str(
                        payload.get("message") or payload.get("text") or ""
                    )
                }
                if action == "worker-reply"
                else {}
            ),
            **(
                {"reason": str(payload.get("reason") or "operator_request")}
                if action == "worker-drain"
                else {}
            ),
        },
    )
    writer.emit(
        "runtime.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=worker_event.id,
        correlation_id=worker_event.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": "queued",
            "event_type": event_type,
            "event_id": worker_event.id,
            "instance_id": instance_id,
        },
    )
    writer.emit(
        "web.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=worker_event.id,
        correlation_id=worker_event.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": "queued",
            "event_type": event_type,
            "event_id": worker_event.id,
            "instance_id": instance_id,
        },
    )
    return {
        "_status_code": 202,
        "ok": True,
        "status": "queued",
        "action": action,
        "requested_action": requested_action,
        "event_type": event_type,
        "event_id": worker_event.id,
        "instance_id": instance_id,
    }


def _handle_assignment_propose(
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
    project_id: str = "",
) -> dict:
    task_id = _task_id_from_payload(payload)
    request = redact_obj(payload)
    role = str(payload.get("role") or payload.get("assigned_to") or "").strip()
    backend = str(payload.get("backend") or "").strip()
    channel_id = str(payload.get("channel_id") or "").strip()
    supervisor = str(payload.get("supervisor") or "").strip()
    assignee_type = str(payload.get("assignee_type") or "").strip().lower()
    if not assignee_type:
        if channel_id:
            assignee_type = "squad"
        elif role or backend:
            assignee_type = "agent"
    assignee_id = str(payload.get("assignee_id") or "").strip()
    if not assignee_id:
        assignee_id = channel_id if assignee_type == "squad" else role
    assignee_label = str(payload.get("assignee_label") or "").strip() or assignee_id
    proposal_seed = {
        "project_id": project_id,
        "task_id": task_id or "",
        "assignee_type": assignee_type,
        "assignee_id": assignee_id,
        "assignee_label": assignee_label,
        "role": role,
        "backend": backend,
        "channel_id": channel_id,
        "supervisor": supervisor,
        "reason": str(payload.get("reason") or ""),
    }
    proposal_id = str(payload.get("proposal_id") or "").strip()
    if not proposal_id:
        digest = hashlib.sha1(
            json.dumps(
                proposal_seed,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8"),
        ).hexdigest()[:12]
        proposal_id = f"assign-{digest}"
    event = writer.emit(
        "assignment.intent.proposed",
        actor="web",
        task_id=task_id,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "proposal_id": proposal_id,
            "project_id": project_id,
            "task_id": task_id or "",
            "assignee_type": assignee_type,
            "assignee_id": assignee_id,
            "assignee_label": assignee_label,
            "role": role,
            "backend": backend,
            "channel_id": channel_id,
            "supervisor": supervisor,
            "reason": str(payload.get("reason") or "operator assignment intent"),
            "dispatches": False,
            "request": request,
        },
    )
    _emit_action_completed(
        writer,
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        status="proposed",
        task_id=task_id,
        extra={
            "proposal_id": proposal_id,
            "event_type": "assignment.intent.proposed",
            "event_id": event.id,
        },
    )
    return {
        "_status_code": 202,
        "ok": True,
        "status": "proposed",
        "action": action,
        "requested_action": requested_action,
        "reason": "assignment intent recorded; runtime dispatch is not changed by this proposal",
        "proposal_id": proposal_id,
        "event_id": event.id,
        "task_id": task_id or "",
    }


def _handle_chat_orchestrator(
    state_dir: Path,
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
    project_root: Path | None = None,
    config: ZfConfig | None = None,
) -> dict:
    if "text_only" in payload:
        from zf.web.main_bot_text_chat import validate_text_chat

        if error := validate_text_chat(payload, requested_action):
            return {"_status_code": 400, "ok": False, "status": "invalid_text_chat",
                    "reason": error, "inference": "not_started"}
    if str(payload.get("source") or "") == "web-channel-workflow-plan":
        authority_error = _channel_workflow_planning_authority_error(
            state_dir,
            payload,
        )
        if authority_error:
            return {
                "_status_code": 403,
                "ok": False,
                "status": "forbidden",
                "action": action,
                "requested_action": requested_action,
                "reason": authority_error,
            }
    payload = bind_channel_conversation(state_dir, payload)
    task_id = _task_id_from_payload(payload)
    payload, terminal = plan_runtime.prepare_web_plan_interaction(
        writer, requested=requested, action=action,
        requested_action=requested_action, task_id=task_id, payload=payload,
    )
    if terminal is not None:
        return terminal
    message = str(payload.get("message") or "").strip()
    headless_backend = canonical_headless_backend(str(payload.get("backend") or ""))
    permission_profile = normalize_kanban_permission_profile(payload.get("permission_profile"))
    user_message = writer.emit(
        "user.message",
        actor="web",
        task_id=task_id,
        causation_id=str(payload.get("plan_answer_event_id") or requested.id),
        payload={
            "source": "kanban",
            "target": "kanban-agent" if headless_backend else "orchestrator",
            "message": message,
            "runtime_delivery": "headless" if headless_backend else "queued_no_runtime",
            "backend": headless_backend or str(payload.get("backend") or ""),
            "permission_profile": permission_profile,
            "project_id": str(payload.get("project_id") or ""),
            "conversation_id": str(payload.get("conversation_id") or ""),
            "thread_key": str(payload.get("thread_key") or ""),
            "permission_escalation_retry_for": str(payload.get("permission_escalation_retry_for") or ""),
            "request": redact_obj(payload),
        },
    )
    # B6(b) 2026-07-11:快照按钮(mode=projection_first)在 headless 后端下
    # 也走确定性快答——否则默认面板(Claude headless)的"快照"会烧一次 LLM。
    # 手打自由问题仍交给 headless agent(任意问答归 agent,快照归投影)。
    projection_first_reply = None
    if str(payload.get("mode") or "").strip() == "projection_first":
        projection_first_reply = _projection_reply_if_requested(
            state_dir, payload, message, task_id,
        )
    if headless_backend and projection_first_reply is None:
        return _handle_headless_kanban_agent_chat(
            state_dir,
            writer,
            requested=requested,
            user_message=user_message,
            action=action,
            requested_action=requested_action,
            payload=payload,
            message=message,
            backend=headless_backend,
            project_root=_resolve_project_root_for_state(state_dir, project_root),
            config=config,
            task_id_from_payload=_task_id_from_payload,
            run_turn=_run_headless_kanban_agent_turn,
        )
    if _is_lifecycle_probe_request(payload, message):
        return _handle_kanban_agent_lifecycle_probe(
            state_dir,
            writer,
            requested=requested,
            user_message=user_message,
            action=action,
            requested_action=requested_action,
            payload=payload,
            message=message,
        )
    reply_event: ZfEvent | None = None
    reply = projection_first_reply or _projection_reply_if_requested(state_dir, payload, message, task_id)
    if reply:
        reply_event = writer.emit(
            "kanban.agent.reply",
            actor="web",
            task_id=task_id,
            causation_id=user_message.id,
            correlation_id=user_message.correlation_id,
            payload=reply,
        )
    writer.emit(
        "runtime.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=reply_event.id if reply_event is not None else user_message.id,
        correlation_id=user_message.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": "queued_no_runtime",
            "message_event_id": user_message.id,
            "reply_event_id": reply_event.id if reply_event is not None else "",
        },
    )
    writer.emit(
        "web.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=reply_event.id if reply_event is not None else user_message.id,
        correlation_id=user_message.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": "queued_no_runtime",
            "reply_event_id": reply_event.id if reply_event is not None else "",
        },
    )
    response = {
        "_status_code": 202,
        "ok": True,
        "status": "queued_no_runtime",
        "action": action,
        "requested_action": requested_action,
        "reason": "message recorded for orchestrator; Web does not attach to the tmux runtime",
        "event_id": user_message.id,
        "trace_id": user_message.correlation_id,
    }
    if reply_event is not None:
        response["reply_event_id"] = reply_event.id
        response["reply"] = redact_obj(reply)
    return response


def _channel_workflow_planning_authority_error(
    state_dir: Path,
    payload: dict,
) -> str:
    return channel_workflow_authority_error(
        state_dir,
        workflow_context_from_payload(payload),
    )


def _run_headless_kanban_agent_turn(
    *,
    state_dir: Path,
    writer: EventWriter,
    user_message: ZfEvent,
    turn_started: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
    message: str,
    backend: str,
    project_root: Path,
    workflow_context: dict[str, Any],
    task_id: str | None,
    thread_key: str,
    turn_id: str,
    run_thread_id: str,
    project_id: str,
    conversation_id: str,
    thinking_level: str = "",
    model: str = "",
    permission_profile: str = KANBAN_AGENT_DEFAULT_PERMISSION_PROFILE,
    config: ZfConfig | None = None,
    durable_run: Any | None = None,
    process_run_id: str = "",
) -> dict:
    turn_started_at = time.monotonic()
    context_started_at = turn_started_at
    text_only = payload.get("text_only") is True
    runtime_snapshot_ref = ""
    task = None
    durable_part_recorder = None
    from zf.web.agent_turn_store import AgentTurnConflict, AgentTurnStore

    def dispatch_next_queue() -> dict[str, Any] | None:
        return safe_dispatch_next_durable_webchat_queue(
            state_dir=state_dir,
            writer=writer,
            durable_run=durable_run,
            backend=backend,
            permission_profile=permission_profile,
            project_root=project_root,
            config=config,
            chat_handler=_handle_chat_orchestrator,
        )

    if durable_run is not None:
        from zf.web.webchat_runtime import (
            DurablePartRecorder,
            fail_durable_run,
            mark_durable_run_running,
        )

        try:
            mark_durable_run_running(state_dir, durable_run)
            durable_part_recorder = DurablePartRecorder(
                state_dir=state_dir,
                run=durable_run,
            )
        except AgentTurnConflict as exc:
            return {
                "_status_code": 409,
                "ok": False,
                "status": "turn_conflict",
                "action": action,
                "requested_action": requested_action,
                "reason": str(exc),
                "turn_id": turn_id,
                "process_run_id": process_run_id or turn_id,
                "thread_key": thread_key,
            }
    runtime_context = prepare_headless_runtime_context(
        state_dir=state_dir,
        project_root=project_root,
        project_id=project_id,
        payload=payload,
        backend=backend,
        task_id=task_id,
        thread_key=thread_key,
        turn_id=turn_id,
        workflow_context=workflow_context,
        writer=writer,
        turn_started=turn_started,
        user_message=user_message,
    )
    task = runtime_context.task
    workflow_context = runtime_context.workflow_context
    runtime_snapshot_ref = runtime_context.snapshot_ref
    stream_flush_interval_s = _headless_stream_flush_interval_s()
    agent_stream = AgentSessionStreamEmitter(
        writer=writer,
        # wrapped run: kanban.agent.reply commits the full answer
        commit_final_text=False,
        identity=AgentSessionIdentity(
            run_id=turn_id,
            thread_id=run_thread_id or thread_key or "main",
            source="kanban-agent.headless",
            actor="web",
            task_id=task_id,
            causation_id=turn_started.id,
            correlation_id=user_message.correlation_id,
            project_id=project_id,
            conversation_id=conversation_id,
            message_id=user_message.id,
            member_id="kanban-agent",
            target_member_id="kanban-agent",
            provider=backend,
            backend=backend,
            snapshot_ref=runtime_snapshot_ref,
        ),
        flush_interval_s=stream_flush_interval_s,
    )
    agent_stream.start()
    delta_emitter = _HeadlessDeltaEmitter(
        writer=writer,
        task_id=task_id,
        turn_started=turn_started,
        user_message=user_message,
        turn_id=turn_id,
        thread_key=thread_key,
        project_id=project_id,
        conversation_id=conversation_id,
        backend=backend,
        agent_session_emitter=agent_stream,
        commit_callback=durable_part_recorder,
        flush_interval_s=stream_flush_interval_s,
    )
    from zf.runtime.channel_profile_registration import registration_context

    channel_prd_context = canonical_channel_prd_context(state_dir)
    channel_group_context = kanban_channel_group_context(
        state_dir, channel_id=payload.get("channel_id"),
        thread_id=payload.get("channel_thread_id") or thread_key or payload.get("thread_id") or "main")
    context_completed_at = time.monotonic()
    provider_started_at = time.monotonic()
    try:
        from zf.web.observability import create_observed_headless_agent
        from zf.web.kanban_turn_context import kanban_turn_context

        agent = create_observed_headless_agent(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
        )
        if text_only:
            from zf.web.main_bot_text_chat import run_text_chat

            result = run_text_chat(
                agent, backend=backend, message=message, thread_id=thread_key, turn_id=turn_id,
                project_id=project_id, conversation_id=conversation_id, model=model,
                thinking_level=thinking_level, on_message=delta_emitter.emit,
                trace_id=user_message.correlation_id or "", process_run_id=process_run_id or turn_id,
            )
        else:
            turn_request = (
                AgentTurnStore(state_dir).get(durable_run.turn_id)["request"] if durable_run else {}
            )
            result = agent.run_turn(
                backend=backend,
                message=message,
                scope=str(payload.get("scope") or "project"),
                task_id=task_id or "",
                thread_key=thread_key,
                context={
                    **kanban_turn_context(
                        writer, user_message, payload, requested_action=requested_action,
                        thread_key=thread_key, turn_id=turn_id, run_thread_id=run_thread_id,
                        project_id=project_id, conversation_id=conversation_id,
                        runtime_snapshot_ref=runtime_snapshot_ref,
                    ),
                    "process_run_id": process_run_id or turn_id,
                    "workflow_route_catalog": workflow_route_catalog(config),
                    "workflow_writer_limits": blocking_writer_limits(config) if config else {},
                    "canonical_channel_prds": channel_prd_context,
                    "channel_profile_catalog": public_channel_profile_catalog(config),
                    "channel_profile_registration": registration_context(project_root, state_dir, config),
                    "current_channel_group": channel_group_context,
                    "workflow_context": workflow_context,
                    "attachment_refs": payload.get("attachment_refs") or [],
                    "conversation_summary": turn_request.get("compact_summary") or {},
                    "thread_context": turn_request.get("thread_context") or {},
                    "agent_profile": turn_request.get("agent_profile") or {},
                },
                on_message=delta_emitter.emit,
                thinking_level=thinking_level,
                **({"model": model} if model else {}),
                permission_profile=permission_profile,
            )
        delta_emitter.flush()
    except Exception as exc:
        provider_completed_at = time.monotonic()
        delta_emitter.flush()
        reason = str(exc)
        turn_outcome = classify_headless_failure(reason)
        if durable_run is not None:
            fail_durable_run(state_dir, durable_run, reason=reason)
        agent_stream.fail(reason=exc, status="failed")
        writer.emit(
            "kanban.agent.turn.failed",
            actor="web",
            task_id=task_id,
            causation_id=turn_started.id,
            correlation_id=user_message.correlation_id,
            payload={
                "turn_id": turn_id,
                "thread_key": thread_key,
                "project_id": project_id,
                "conversation_id": conversation_id,
                "backend": backend,
                "status": "failed", **turn_outcome,
                "reason": reason,
                "delta_count": delta_emitter.delta_seq,
                **_kanban_turn_timing_payload(
                    turn_started_at=turn_started_at,
                    context_started_at=context_started_at,
                    context_completed_at=context_completed_at,
                    provider_started_at=provider_started_at,
                    provider_completed_at=provider_completed_at,
                    first_output_at=delta_emitter.first_output_at,
                ),
            },
        )
        writer.emit(
            "runtime.action.failed",
            actor="web",
            task_id=task_id,
            causation_id=turn_started.id,
            correlation_id=user_message.correlation_id,
            payload={
                "action": action,
                "requested_action": requested_action,
                "status": "failed",
                "backend": backend,
                "reason": reason,
                "message_event_id": user_message.id,
            },
        )
        writer.emit(
            "web.action.failed",
            actor="web",
            task_id=task_id,
            causation_id=turn_started.id,
            correlation_id=user_message.correlation_id,
            payload={
                "action": action,
                "requested_action": requested_action,
                "status": "failed",
                "backend": backend,
                "reason": reason,
            },
        )
        return {
            "_status_code": 503,
            "ok": False,
            "status": "failed",
            "action": action,
            "requested_action": requested_action,
            "reason": reason,
            "event_id": user_message.id,
            "turn_id": turn_id,
            "thread_key": thread_key,
            "queue_dispatch": dispatch_next_queue(),
        }
    provider_completed_at = time.monotonic()
    from zf.web.observability import emit_headless_telemetry_events

    emit_headless_telemetry_events(
        writer=writer,
        result=result,
        task_id=task_id,
        causation_id=turn_started.id,
        correlation_id=user_message.correlation_id,
    )
    plan_started_at = provider_completed_at
    plan_draft = action_proposal = None
    if not text_only:
        result, plan_draft, action_proposal = plan_runtime.prepare_headless_artifacts(
            result, state_dir=state_dir, project_root=project_root, writer=writer, turn_started=turn_started,
            user_message=user_message, message=message, payload=payload, config=config,
            project_id=project_id, conversation_id=conversation_id, thread_key=thread_key, turn_id=turn_id,
            backend=backend, task_id=task_id, workflow_context=workflow_context,
            channel_prd_context=channel_prd_context,
            validate_payload=lambda action, body: _validate_action_payload(action, body, config=config),
        )
    turn_outcome = classify_headless_result(result)
    reply = {
        "source": "kanban-agent.headless",
        "backend": result.backend,
        "answer": result.reply,
        **({"text_only": True} if text_only else {}),
        "mutates_task_state": False,
        "turn_id": turn_id,
        "thread_key": thread_key,
        "project_id": project_id,
        "conversation_id": conversation_id,
        "thread_id": result.thread_id,
        "provider_session_id": result.provider_session_id,
        "resumed": result.resumed,
        "fallback_reason": result.fallback_reason,
        "usage": result.usage,
        "status": result.status,
        "error": result.error,
        "permission_profile": permission_profile,
        **({"telemetry": dict(result.telemetry)} if result.telemetry else {}),
        **turn_outcome,
    }
    try:
        from zf.runtime.agent_session_output import apply_agent_output_contract

        reply = apply_agent_output_contract(
            state_dir,
            reply,
            text_keys=("answer", "error"),
            threshold_bytes=_kanban_agent_sidecar_threshold_bytes(),
            metadata={
                "source": "kanban-agent.headless",
                "producer": "web",
                "run_id": turn_id,
                "turn_id": turn_id,
                "thread_id": thread_key,
                "part_id": "final-reply",
                "message_type": "reply",
                "project_id": project_id,
                "conversation_id": conversation_id,
                "task_id": task_id or "",
            },
        )
    except Exception:
        pass
    proposal_event: ZfEvent | None = None
    if plan_draft is not None:
        reply["plan_request"] = plan_draft.request
    if action_proposal is not None:
        proposal_event = ZfEvent(
            type=PROPOSAL_EVENT,
            actor="web",
            task_id=task_id,
            correlation_id=user_message.correlation_id,
        )
        action_proposal["proposal_event_id"] = proposal_event.id
        reply["action_proposal"] = action_proposal
    reply_event = writer.emit(
        "kanban.agent.reply",
        actor="web",
        task_id=task_id,
        causation_id=user_message.id,
        correlation_id=user_message.correlation_id,
        payload=redact_obj(reply),
    )
    plan_runtime.append_headless_plan_draft(
        writer,
        plan_draft,
        reply_event=reply_event,
    )
    if proposal_event is not None and action_proposal is not None:
        proposal_event.causation_id = reply_event.id
        proposal_event.payload = {
            "turn_id": turn_id,
            "thread_key": thread_key,
            "project_id": project_id,
            "conversation_id": conversation_id,
            "reply_event_id": reply_event.id,
            "proposal": redact_obj(action_proposal),
        }
        writer.append(proposal_event)
    plan_completed_at = time.monotonic()
    if not result.ok:
        if durable_run is not None:
            from zf.web.webchat_runtime import fail_durable_run

            fail_durable_run(
                state_dir,
                durable_run,
                reason=result.error or result.status,
            )
        agent_stream.fail(
            reason=result.error or result.status,
            status=result.status,
            provider_session_id=result.provider_session_id,
            usage=result.usage,
            permission_snapshot=result.permission_snapshot,
            permission_drift=result.permission_drift,
        )
        if result.permission_snapshot:
            emit_provider_permission_snapshot(
                writer,
                task_id=task_id,
                causation_id=reply_event.id,
                correlation_id=user_message.correlation_id,
                actor="web",
                snapshot=result.permission_snapshot,
                drift=result.permission_drift,
            )
        writer.emit(
            "kanban.agent.turn.failed",
            actor="web",
            task_id=task_id,
            causation_id=reply_event.id,
            correlation_id=user_message.correlation_id,
            payload={
                "turn_id": turn_id,
                "thread_key": thread_key,
                "project_id": project_id,
                "conversation_id": conversation_id,
                "backend": backend,
                "permission_profile": permission_profile,
                "thread_id": result.thread_id,
                "provider_session_id": result.provider_session_id,
                "status": result.status, **turn_outcome,
                "reason": result.error or result.status,
                "delta_count": delta_emitter.delta_seq,
                "reply_event_id": reply_event.id,
                **_kanban_turn_timing_payload(
                    turn_started_at=turn_started_at,
                    context_started_at=context_started_at,
                    context_completed_at=context_completed_at,
                    provider_started_at=provider_started_at,
                    provider_completed_at=provider_completed_at,
                    first_output_at=delta_emitter.first_output_at,
                    plan_started_at=plan_started_at,
                    plan_completed_at=plan_completed_at,
                ),
            },
        )
        writer.emit(
            "runtime.action.failed",
            actor="web",
            task_id=task_id,
            causation_id=reply_event.id,
            correlation_id=user_message.correlation_id,
            payload={
                "action": action,
                "requested_action": requested_action,
                "status": result.status,
                "backend": backend,
                "reason": result.error or result.status,
                "message_event_id": user_message.id,
                "reply_event_id": reply_event.id,
            },
        )
        writer.emit(
            "web.action.failed",
            actor="web",
            task_id=task_id,
            causation_id=reply_event.id,
            correlation_id=user_message.correlation_id,
            payload={
                "action": action,
                "requested_action": requested_action,
                "status": result.status,
                "backend": backend,
                "reason": result.error or result.status,
                "reply_event_id": reply_event.id,
            },
        )
        return {
            "_status_code": 503,
            "ok": False,
            "status": result.status,
            "action": action,
            "requested_action": requested_action,
            "reason": result.error or result.status,
            "event_id": user_message.id,
            "reply_event_id": reply_event.id,
            "turn_id": turn_id,
            "thread_key": thread_key,
            "reply": redact_obj(reply),
            "queue_dispatch": dispatch_next_queue(),
        }
    durable_settlement: dict[str, Any] = {"state": "completed", "applied": False}
    if durable_run is not None:
        from zf.web.webchat_runtime import settle_durable_reply

        durable_settlement = settle_durable_reply(
            state_dir=state_dir,
            run=durable_run,
            reply=result.reply,
            provider_session_id=result.provider_session_id,
            ok=True,
            plan_request=(plan_draft.request if plan_draft is not None else None),
            action_proposal=action_proposal,
            invalid_interaction_draft=(
                durable_part_recorder.invalid_interaction_draft
                if durable_part_recorder is not None
                else None
            ),
        )
        if not durable_settlement.get("applied") and durable_settlement.get("state") == "cancelled":
            agent_stream.fail(
                reason="operator_cancelled",
                status="cancelled",
                provider_session_id=result.provider_session_id,
            )
            return {
                "_status_code": 409,
                "ok": False,
                "status": "cancelled",
                "action": action,
                "requested_action": requested_action,
                "reason": "late provider completion ignored after cancellation",
                "event_id": user_message.id,
                "reply_event_id": reply_event.id,
                "turn_id": turn_id,
                "thread_key": thread_key,
                "queue_dispatch": dispatch_next_queue(),
            }
        if durable_settlement.get("applied") and durable_settlement.get("state") == "failed":
            reason = "; ".join(
                str(item) for item in durable_settlement.get("errors", []) if str(item)
            ) or "durable WebChat settlement rejected"
            agent_stream.fail(
                reason=reason,
                status="invalid_interaction_contract",
                provider_session_id=result.provider_session_id,
            )
            writer.emit(
                "kanban.agent.turn.failed",
                actor="web",
                task_id=task_id,
                causation_id=reply_event.id,
                correlation_id=user_message.correlation_id,
                payload={
                    "turn_id": turn_id,
                    "thread_key": thread_key,
                    "project_id": project_id,
                    "conversation_id": conversation_id,
                    "backend": backend,
                    "status": "invalid_interaction_contract",
                    "reason": reason,
                    "artifact_ref": str(
                        durable_settlement.get("invalid_artifact", {}).get("storage_uri") or ""
                    ),
                    "delta_count": delta_emitter.delta_seq,
                    **_kanban_turn_timing_payload(
                        turn_started_at=turn_started_at,
                        context_started_at=context_started_at,
                        context_completed_at=context_completed_at,
                        provider_started_at=provider_started_at,
                        provider_completed_at=provider_completed_at,
                        first_output_at=delta_emitter.first_output_at,
                    ),
                },
            )
            for event_type in ("runtime.action.failed", "web.action.failed"):
                writer.emit(
                    event_type,
                    actor="web",
                    task_id=task_id,
                    causation_id=reply_event.id,
                    correlation_id=user_message.correlation_id,
                    payload={
                        "action": action,
                        "requested_action": requested_action,
                        "status": "invalid_interaction_contract",
                        "reason": reason,
                        "reply_event_id": reply_event.id,
                    },
                )
            return {
                "_status_code": 422,
                "ok": False,
                "status": "invalid_interaction_contract",
                "action": action,
                "requested_action": requested_action,
                "reason": reason,
                "event_id": user_message.id,
                "reply_event_id": reply_event.id,
                "turn_id": turn_id,
                "thread_key": thread_key,
                "reply": redact_obj(reply),
                "queue_dispatch": dispatch_next_queue(),
            }
    logical_turn_state = str(durable_settlement.get("state") or "completed")
    agent_stream.complete(
        status=logical_turn_state,
        reason=(
            "zaofu agent is waiting for owner input"
            if logical_turn_state == "waiting_input"
            else "zaofu agent reply completed"
        ),
        provider_session_id=result.provider_session_id,
        usage=result.usage,
        permission_snapshot=result.permission_snapshot,
        permission_drift=result.permission_drift,
    )
    if result.permission_snapshot:
        emit_provider_permission_snapshot(
            writer,
            task_id=task_id,
            causation_id=reply_event.id,
            correlation_id=user_message.correlation_id,
            actor="web",
            snapshot=result.permission_snapshot,
            drift=result.permission_drift,
        )
    writer.emit(
        "kanban.agent.turn.completed",
        actor="web",
        task_id=task_id,
        causation_id=reply_event.id,
        correlation_id=user_message.correlation_id,
        payload={
            "turn_id": turn_id,
            "thread_key": thread_key,
            "project_id": project_id,
            "conversation_id": conversation_id,
            "backend": backend,
            "permission_profile": permission_profile,
            "thread_id": result.thread_id,
            "provider_session_id": result.provider_session_id,
            "status": logical_turn_state, **turn_outcome,
            "delta_count": delta_emitter.delta_seq,
            "reply_event_id": reply_event.id,
            "has_action_proposal": action_proposal is not None,
            "logical_state": logical_turn_state,
            **_kanban_turn_timing_payload(
                turn_started_at=turn_started_at,
                context_started_at=context_started_at,
                context_completed_at=context_completed_at,
                provider_started_at=provider_started_at,
                provider_completed_at=provider_completed_at,
                first_output_at=delta_emitter.first_output_at,
                plan_started_at=plan_started_at,
                plan_completed_at=plan_completed_at,
            ),
        },
    )
    # The provider attempt is settled even when the logical turn waits for
    # input; durable parts/interactions are now the replay source.
    _bus = live_delta_bus_for_writer(writer)
    if _bus is not None:
        _bus.discard(turn_id)
    writer.emit(
        "kanban.agent.message.completed",
        actor="web",
        task_id=task_id,
        causation_id=reply_event.id,
        correlation_id=user_message.correlation_id,
        payload={
            "turn_id": turn_id,
            "thread_key": thread_key,
            "project_id": project_id,
            "conversation_id": conversation_id,
            "backend": backend,
            "permission_profile": permission_profile,
            "thread_id": result.thread_id,
            "provider_session_id": result.provider_session_id,
            "status": logical_turn_state,
            "reply_event_id": reply_event.id,
            "has_action_proposal": action_proposal is not None,
        },
    )
    writer.emit(
        "runtime.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=reply_event.id,
        correlation_id=user_message.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": logical_turn_state,
            "backend": backend,
            "permission_profile": permission_profile,
            "message_event_id": user_message.id,
            "reply_event_id": reply_event.id,
        },
    )
    writer.emit(
        "web.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=reply_event.id,
        correlation_id=user_message.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": logical_turn_state,
            "backend": backend,
            "reply_event_id": reply_event.id,
        },
    )
    queue_dispatch = (
        dispatch_next_queue()
        if logical_turn_state
        in {"completed", "failed", "cancelled", "abandoned"}
        else None
    )
    return {
        "_status_code": 200,
        "ok": True,
        "status": logical_turn_state,
        "action": action,
        "requested_action": requested_action,
        "reason": (
            "zaofu agent is waiting for owner input"
            if logical_turn_state == "waiting_input"
            else "zaofu agent reply completed"
        ),
        "event_id": user_message.id,
        "reply_event_id": reply_event.id,
        "turn_id": turn_id,
        "thread_key": thread_key,
        "trace_id": user_message.correlation_id,
        "permission_profile": permission_profile,
        "reply": redact_obj(reply),
        "queue_dispatch": queue_dispatch,
    }


# Extraction logic moved verbatim to zf/web/proposal_extraction.py so the
# Feishu specialist conversation (no-fastapi CLI context) shares the exact
# same gates. These wrappers keep the historical server-local names and bind
# the server's full config-aware payload validator.
def _headless_action_proposal(
    answer: str,
    *,
    user_message: str = "",
    proposal_context: dict[str, Any] | None = None,
    config: ZfConfig | None = None,
) -> dict[str, Any] | None:
    return extract_action_proposal(
        answer,
        user_message=user_message,
        proposal_context=proposal_context,
        validate_payload=lambda action, payload: _validate_action_payload(
            action,
            payload,
            config=config,
        ),
    )


def _handle_start_collaboration(
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
) -> dict:
    task_id = _task_id_from_payload(payload)
    intent = str(payload.get("intent") or payload.get("message") or "").strip()
    event = writer.emit(
        "user.intent.submitted",
        actor="web",
        task_id=task_id,
        causation_id=requested.id,
        payload={
            "source": "kanban",
            "target": "orchestrator",
            "intent": intent,
            "title": str(payload.get("title") or ""),
            "runtime_delivery": "queued_no_runtime",
            "request": redact_obj(payload),
        },
    )
    writer.emit(
        "runtime.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=event.id,
        correlation_id=event.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": "queued_no_runtime",
            "intent_event_id": event.id,
        },
    )
    writer.emit(
        "web.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=event.id,
        correlation_id=event.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": "queued_no_runtime",
        },
    )
    return {
        "_status_code": 202,
        "ok": True,
        "status": "queued_no_runtime",
        "action": action,
        "requested_action": requested_action,
        "reason": "collaboration intent recorded; orchestrator runtime owns execution",
        "event_id": event.id,
        "trace_id": event.correlation_id,
    }




def _handle_kanban_agent_lifecycle_probe(
    state_dir: Path,
    writer: EventWriter,
    *,
    requested: ZfEvent,
    user_message: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
    message: str,
) -> dict:
    title = _lifecycle_probe_title(payload, message)
    create_payload = {
        "title": title,
        "source": "kanban-agent",
        "contract": {
            "behavior": "Probe zaofu agent task creation and lifecycle status management.",
            "verification": "Created and moved through backlog -> in_progress -> done by controlled Web actions.",
            "acceptance": "snapshot shows final done/archive projection",
        },
    }
    create_response = _run_kanban_agent_child_action(
        state_dir,
        writer,
        user_message=user_message,
        action="create-task",
        payload=create_payload,
        task_id=None,
    )
    if not create_response.get("ok"):
        return _lifecycle_probe_failed_response(
            writer,
            requested=requested,
            user_message=user_message,
            action=action,
            requested_action=requested_action,
            reason=str(create_response.get("reason") or "create-task failed"),
            step="create-task",
        )

    task_id = str(create_response.get("task_id") or "")
    steps: list[dict[str, str]] = [
        {
            "action": "create-task",
            "task_id": task_id,
            "status": "backlog",
            "result": str(create_response.get("status") or "completed"),
        },
    ]
    for status in ("in_progress", "done"):
        update_payload = {
            "task_id": task_id,
            "status": status,
            "source": "kanban-agent",
        }
        update_response = _run_kanban_agent_child_action(
            state_dir,
            writer,
            user_message=user_message,
            action="update-task",
            payload=update_payload,
            task_id=task_id,
        )
        if not update_response.get("ok"):
            return _lifecycle_probe_failed_response(
                writer,
                requested=requested,
                user_message=user_message,
                action=action,
                requested_action=requested_action,
                reason=str(update_response.get("reason") or f"update-task {status} failed"),
                step=f"update-task:{status}",
                task_id=task_id,
            )
        steps.append({
            "action": "update-task",
            "task_id": task_id,
            "status": status,
            "result": str(update_response.get("status") or "completed"),
        })

    answer = (
        f"Created {task_id} as backlog for {title}. "
        f"Then moved {task_id} to in_progress and finally to done. "
        "Board truth was updated through controlled create-task/update-task actions; "
        "the final task is available from the Done/archive projection."
    )
    reply = {
        "source": "deterministic_lifecycle_probe",
        "scope": "project",
        "task_id": task_id,
        "title": title,
        "answer": answer,
        "mutates_task_state": True,
        "runtime_followup": "completed",
        "status_sequence": ["backlog", "in_progress", "done"],
        "actions": steps,
        "evidence_refs": [{"kind": "task", "id": task_id}],
    }
    reply_event = writer.emit(
        "kanban.agent.reply",
        actor="web",
        task_id=task_id,
        causation_id=user_message.id,
        correlation_id=user_message.correlation_id,
        payload=reply,
    )
    _emit_action_completed(
        writer,
        requested=requested,
        event=reply_event,
        action=action,
        requested_action=requested_action,
        status="completed",
        task_id=task_id,
        extra={
            "message_event_id": user_message.id,
            "reply_event_id": reply_event.id,
            "task_id": task_id,
            "status_sequence": ["backlog", "in_progress", "done"],
        },
    )
    return {
        "_status_code": 200,
        "ok": True,
        "status": "completed",
        "action": action,
        "requested_action": requested_action,
        "reason": "zaofu agent lifecycle probe completed through controlled task actions",
        "event_id": user_message.id,
        "reply_event_id": reply_event.id,
        "task_id": task_id,
        "reply": redact_obj(reply),
    }


def _run_kanban_agent_child_action(
    state_dir: Path,
    writer: EventWriter,
    *,
    user_message: ZfEvent,
    action: str,
    payload: dict,
    task_id: str | None,
) -> dict:
    requested = writer.emit(
        "web.action.requested",
        actor="kanban-agent",
        task_id=task_id,
        causation_id=user_message.id,
        correlation_id=user_message.correlation_id,
        payload={
            "action": action,
            "requested_action": action,
            "request": redact_obj(payload),
            "source": "kanban-agent.lifecycle_probe",
        },
    )
    writer.emit(
        "runtime.action.accepted",
        actor="kanban-agent",
        task_id=task_id,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "action": action,
            "requested_action": action,
            "source": "kanban-agent.lifecycle_probe",
        },
    )
    if action == "create-task":
        return _handle_create_task(
            state_dir,
            writer,
            requested=requested,
            action=action,
            requested_action=action,
            payload=payload,
        )
    if action == "update-task":
        return _handle_update_task(
            state_dir,
            writer,
            requested=requested,
            action=action,
            requested_action=action,
            payload=payload,
        )
    return {
        "ok": False,
        "status": "unsupported_action",
        "reason": f"unsupported lifecycle probe action: {action}",
    }


def _lifecycle_probe_failed_response(
    writer: EventWriter,
    *,
    requested: ZfEvent,
    user_message: ZfEvent,
    action: str,
    requested_action: str,
    reason: str,
    step: str,
    task_id: str | None = None,
) -> dict:
    reply = {
        "source": "deterministic_lifecycle_probe",
        "scope": "project",
        "task_id": task_id or "",
        "answer": f"zaofu agent lifecycle probe stopped at {step}: {reason}",
        "mutates_task_state": True,
        "runtime_followup": "failed",
        "failed_step": step,
    }
    reply_event = writer.emit(
        "kanban.agent.reply",
        actor="web",
        task_id=task_id,
        causation_id=user_message.id,
        correlation_id=user_message.correlation_id,
        payload=reply,
    )
    writer.emit(
        "runtime.action.failed",
        actor="web",
        task_id=task_id,
        causation_id=reply_event.id,
        correlation_id=reply_event.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "reason": reason,
            "failed_step": step,
        },
    )
    writer.emit(
        "web.action.failed",
        actor="web",
        task_id=task_id,
        causation_id=reply_event.id,
        correlation_id=reply_event.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "reason": reason,
            "failed_step": step,
        },
    )
    return {
        "_status_code": 409,
        "ok": False,
        "status": "failed",
        "action": action,
        "requested_action": requested_action,
        "reason": reason,
        "event_id": requested.id,
        "reply_event_id": reply_event.id,
        "reply": redact_obj(reply),
    }


def _lifecycle_probe_title(payload: dict, message: str) -> str:
    explicit = str(payload.get("probe_title") or payload.get("title") or "").strip()
    if explicit:
        return explicit
    for marker in ("测试任务:", "测试任务：", "task:", "Task:", "任务:", "任务："):
        if marker not in message:
            continue
        tail = message.split(marker, 1)[1].strip()
        for separator in ("\n", "要求", "然后", "先放", "。"):
            if separator in tail:
                tail = tail.split(separator, 1)[0].strip()
        tail = tail.strip(" .。,:，")
        if tail:
            return tail
    suffix = hashlib.sha1(message.encode("utf-8")).hexdigest()[:8]
    return f"zaofu agent lifecycle probe {suffix}"


def _handle_request_fanout(
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
    config: ZfConfig | None = None,
) -> dict:
    stage_id = str(payload.get("stage_id") or "")
    stage = _workflow_stage(config, stage_id)
    topology = str(getattr(stage, "topology", "") or "")
    target_ref = str(payload.get("target_ref") or getattr(stage, "target_ref", "") or "")
    fanout_id = str(payload.get("fanout_id") or "") or _requested_fanout_id(stage_id, payload)
    task_id = _task_id_from_payload(payload)
    event = writer.emit(
        "fanout.requested",
        actor="web",
        task_id=task_id,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "fanout_id": fanout_id,
            "stage_id": stage_id,
            "topology": topology,
            "target_ref": target_ref,
            "pdd_id": str(payload.get("pdd_id") or ""),
            "trace_id": str(payload.get("trace_id") or requested.correlation_id or ""),
            "requested_by": str(payload.get("requested_by") or "kanban"),
            "reason": str(payload.get("reason") or ""),
            "runtime_delivery": "queued_no_runtime",
            "request": redact_obj(payload),
        },
    )
    writer.emit(
        "runtime.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=event.id,
        correlation_id=event.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": "requested",
            "fanout_id": fanout_id,
            "stage_id": stage_id,
        },
    )
    writer.emit(
        "web.action.completed",
        actor="web",
        task_id=task_id,
        causation_id=event.id,
        correlation_id=event.correlation_id,
        payload={
            "action": action,
            "requested_action": requested_action,
            "status": "requested",
            "fanout_id": fanout_id,
        },
    )
    return {
        "_status_code": 202,
        "ok": True,
        "status": "requested",
        "action": action,
        "requested_action": requested_action,
        "reason": "fanout request recorded; orchestrator runtime owns child dispatch",
        "fanout_id": fanout_id,
        "event_id": event.id,
    }


def _handle_start_operator_session(
    state_dir: Path,
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
) -> dict:
    backend = str(payload.get("backend") or "").strip() or str(
        os.environ.get("ZF_KANBAN_AGENT_BACKEND", "")
        or getattr(getattr(config, "orchestrator", None), "backend", "")
        or "deterministic"
    )
    backend = _canonical_operator_backend(backend) or _default_operator_backend(
        _canonical_operator_backend(
            os.environ.get("ZF_KANBAN_AGENT_BACKEND", "")
            or getattr(getattr(config, "orchestrator", None), "backend", "")
        )
    )
    task_id = _task_id_from_payload(payload) or ""
    manager = _operator_session_manager(
        state_dir,
        project_root=_resolve_project_root_for_state(state_dir, project_root),
    )
    start = manager.start(
        backend=backend,
        scope="project",
        task_id=task_id,
        force=_truthy(payload.get("force")),
        cols=_positive_int(payload.get("cols"), default=120, minimum=20, maximum=1000),
        rows=_positive_int(payload.get("rows"), default=30, minimum=5, maximum=1000),
        skills_available=_operator_skills_available(
            state_dir,
            config=config,
            project_root=project_root,
        ),
    )
    session = redact_obj(start.session)
    session_path = state_dir / "operator" / "kanban-agent.json"
    atomic_write_text(
        session_path,
        json.dumps(session, ensure_ascii=False, indent=2) + "\n",
    )
    if not start.ok:
        event = writer.emit(
            "operator.session.failed",
            actor="web",
            task_id=task_id or None,
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                **session,
                "reason": start.reason,
                "request": redact_obj(payload),
            },
        )
        return _action_failed(
            writer,
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id or None,
            reason=start.reason,
            status_code=503,
            status="runtime_failed",
        ) | {"event_id": event.id, "result": session}

    event = writer.emit(
        "operator.session.started",
        actor="web",
        task_id=task_id or None,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            **session,
            "start_status": start.status,
            "request": redact_obj(payload),
        },
    )
    _emit_action_completed(
        writer,
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        status="runtime_accepted",
        task_id=task_id or None,
        extra={
            "session_id": session.get("session_id", "kanban-agent:project"),
            "backend": backend,
            "scope": "project",
            "context_task_id": task_id,
            "terminal_status": start.status,
            "output_seq": session.get("output_seq", 0),
        },
    )
    return {
        "_status_code": 202,
        "ok": True,
        "status": "runtime_accepted",
        "action": action,
        "requested_action": requested_action,
        "reason": start.reason,
        "event_id": event.id,
        "result": session,
    }


def _handle_create_task(
    state_dir: Path,
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
) -> dict:
    store = TaskStore(state_dir / "kanban.json")
    task_id = str(payload.get("task_id") or payload.get("id") or "").strip()
    if task_id and store.get(task_id) is not None:
        return _action_failed(
            writer,
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id,
            reason=f"task {task_id!r} already exists",
            status_code=409,
            status="conflict",
        )
    task = Task(
        id=task_id or Task().id,
        title=str(payload.get("title") or "").strip(),
        key=str(payload.get("key") or payload.get("feature_id") or ""),
        priority=_task_priority(payload.get("priority")),
        assigned_to=_optional_str(payload.get("assigned_to") or payload.get("owner")),
        skills_required=_string_list(payload.get("skills_required") or payload.get("skills")),
        blocked_by=_string_list(payload.get("blocked_by")),
        contract=_task_contract_from_payload(payload.get("contract")),
    )
    try:
        created = store.add(task)
    except Exception as exc:
        return _action_failed(
            writer,
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task.id,
            reason=str(exc),
            status_code=409,
        )
    event = writer.emit(
        "task.created",
        actor="web",
        task_id=created.id,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "source": "kanban-agent",
            "task": redact_obj(asdict(created)),
            "request": redact_obj(payload),
        },
    )
    _emit_action_completed(
        writer,
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        status="completed",
        task_id=created.id,
        extra={"task_id": created.id},
    )
    task_payload = redact_obj(asdict(created))
    return {
        "_status_code": 201,
        "ok": True,
        "status": "completed",
        "action": action,
        "requested_action": requested_action,
        "reason": f"task {created.id} created through controlled Kanban action",
        "event_id": event.id,
        "task_id": created.id,
        "result": {"task": task_payload},
    }


def _handle_update_task(
    state_dir: Path,
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
) -> dict:
    store = TaskStore(state_dir / "kanban.json")
    task_id = str(payload.get("task_id") or "").strip()
    task = store.get(task_id)
    if task is None:
        return _action_failed(
            writer,
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id,
            reason=f"task {task_id!r} not found",
            status_code=404,
            status="not_found",
        )
    updates = _task_updates_from_payload(task, payload)
    if not updates:
        return _action_failed(
            writer,
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id,
            reason="no supported task fields to update",
            status_code=422,
            status="invalid_payload",
        )
    is_probe = isinstance(requested.payload, dict) and requested.payload.get("source") == "kanban-agent.lifecycle_probe"
    if not is_probe and updates.get("status") == "done" and task.status != "done" and not _task_has_completion_gate_evidence(task, writer.event_log):
        return _action_failed(writer, requested=requested, action=action, requested_action=requested_action,
                              task_id=task_id, reason="terminal status 'done' requires verification gate evidence",
                              status_code=409, status="gate_evidence_required")
    updated = store.update(task_id, **updates)
    if updated is None:
        return _action_failed(
            writer,
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id,
            reason=f"task {task_id!r} not found",
            status_code=404,
            status="not_found",
        )
    event = writer.emit(
        "task.updated",
        actor="web",
        task_id=task_id,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "source": "kanban-agent",
            "updates": redact_obj(updates),
            "unsupported_metadata": redact_obj(_task_metadata_payload(payload)),
            "task": redact_obj(asdict(updated)),
        },
    )
    _emit_action_completed(
        writer,
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        status="completed",
        task_id=task_id,
        extra={"task_id": task_id},
    )
    return {
        "ok": True,
        "status": "completed",
        "action": action,
        "requested_action": requested_action,
        "reason": f"task {task_id} updated through controlled Kanban action",
        "event_id": event.id,
        "task_id": task_id,
        "result": {"task": redact_obj(asdict(updated))},
    }


def _handle_decompose_feature(
    state_dir: Path,
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
) -> dict:
    store = TaskStore(state_dir / "kanban.json")
    feature_id = str(payload.get("feature_id") or payload.get("pdd_id") or "").strip()
    raw_items = payload.get("tasks") or payload.get("titles") or []
    created_tasks = []
    for index, item in enumerate(raw_items, start=1):
        item_payload = item if isinstance(item, dict) else {"title": str(item)}
        title = str(item_payload.get("title") or "").strip()
        if not title:
            continue
        task = Task(
            title=title,
            key=str(item_payload.get("key") or (f"{feature_id}:{index}" if feature_id else "")),
            priority=_task_priority(item_payload.get("priority")),
            assigned_to=_optional_str(item_payload.get("assigned_to") or item_payload.get("owner")),
            skills_required=_string_list(item_payload.get("skills_required") or item_payload.get("skills")),
            blocked_by=_string_list(item_payload.get("blocked_by")),
            contract=_task_contract_from_payload(item_payload.get("contract")),
        )
        created = store.add(task)
        created_tasks.append(created)
        writer.emit(
            "task.created",
            actor="web",
            task_id=created.id,
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                "source": "kanban-agent",
                "feature_id": feature_id,
                "task": redact_obj(asdict(created)),
                "request": redact_obj(item_payload),
            },
        )
    event = writer.emit(
        "feature.decomposed",
        actor="web",
        task_id=None,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "source": "kanban-agent",
            "feature_id": feature_id,
            "task_ids": [task.id for task in created_tasks],
            "request": redact_obj(payload),
        },
    )
    _emit_action_completed(
        writer,
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        status="completed",
        task_id=None,
        extra={"task_ids": [task.id for task in created_tasks]},
    )
    return {
        "_status_code": 201,
        "ok": True,
        "status": "completed",
        "action": action,
        "requested_action": requested_action,
        "reason": f"{len(created_tasks)} tasks created from feature decomposition",
        "event_id": event.id,
        "result": {"tasks": [redact_obj(asdict(task)) for task in created_tasks]},
    }


def _handle_link_evidence(
    state_dir: Path,
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
) -> dict:
    task_id = str(payload.get("task_id") or "").strip()
    store = TaskStore(state_dir / "kanban.json")
    task = store.get(task_id)
    if task is None:
        return _action_failed(
            writer,
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id,
            reason=f"task {task_id!r} not found",
            status_code=404,
            status="not_found",
        )
    evidence = _task_evidence_from_payload(task, payload.get("evidence") or payload)
    updated = store.update(task_id, evidence=evidence) if evidence is not None else task
    event = writer.emit(
        "task.evidence_linked",
        actor="web",
        task_id=task_id,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "source": "kanban-agent",
            "links": redact_obj({
                key: payload.get(key)
                for key in ("pdd_id", "tdd_id", "trace_id", "fanout_id", "run_id", "workdir", "task_ref")
                if payload.get(key)
            }),
            "evidence": redact_obj(asdict(evidence)) if evidence is not None else {},
        },
    )
    _emit_action_completed(
        writer,
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        status="completed",
        task_id=task_id,
        extra={"task_id": task_id},
    )
    return {
        "ok": True,
        "status": "completed",
        "action": action,
        "requested_action": requested_action,
        "reason": f"evidence linked to task {task_id}",
        "event_id": event.id,
        "task_id": task_id,
        "result": {"task": redact_obj(asdict(updated)) if updated else {}},
    }


def _handle_archive_task(
    state_dir: Path,
    writer: EventWriter,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict,
) -> dict:
    task_id = str(payload.get("task_id") or "").strip()
    terminal_status = str(payload.get("status") or "cancelled").strip()
    if terminal_status not in {"done", "cancelled"}:
        terminal_status = "cancelled"
    store = TaskStore(state_dir / "kanban.json")
    task = store.get(task_id)
    if task is None:
        return _action_failed(
            writer,
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id,
            reason=f"task {task_id!r} not found",
            status_code=404,
            status="not_found",
        )
    archived = store.update(task_id, status=terminal_status)
    event = writer.emit(
        "task.archived",
        actor="web",
        task_id=task_id,
        causation_id=requested.id,
        correlation_id=requested.correlation_id,
        payload={
            "source": "kanban-agent",
            "status": terminal_status,
            "reason": str(payload.get("reason") or ""),
        },
    )
    _emit_action_completed(
        writer,
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        status="completed",
        task_id=task_id,
        extra={"task_id": task_id, "terminal_status": terminal_status},
    )
    return {
        "ok": True,
        "status": "completed",
        "action": action,
        "requested_action": requested_action,
        "reason": f"task {task_id} archived as {terminal_status}",
        "event_id": event.id,
        "task_id": task_id,
        "result": {"task": redact_obj(asdict(archived)) if archived else {}},
    }


































































def _web_action_token_configured() -> bool:
    from zf.integrations.controller.access import request_authority
    return request_authority.get() is None and bool(os.environ.get("ZF_WEB_ACTION_TOKEN", ""))




def _web_session_ttl_seconds() -> int:
    raw = os.environ.get("ZF_WEB_SESSION_TTL_SECONDS", "").strip()
    try:
        value = int(raw) if raw else 12 * 60 * 60
    except ValueError:
        value = 12 * 60 * 60
    return max(60, min(value, 7 * 24 * 60 * 60))


def _web_session_cookie(request: Request) -> str | None:
    return request.cookies.get(_WEB_SESSION_COOKIE)


def _operator_websocket_authorized(websocket: WebSocket) -> bool:
    if not terminal_routes._same_origin(websocket, terminal_routes.terminal_host_config(None)):
        return False
    from zf.integrations.controller.access import request_authority
    authority = request_authority.get()
    if authority is not None:
        return authority
    grant = current_grant.get()
    if grant is not None:
        return grant.writable
    configured_token = os.environ.get("ZF_WEB_ACTION_TOKEN", "")
    supplied = (
        websocket.headers.get("x-zf-web-token")
        or websocket.query_params.get("token")
        or _bearer_token(websocket.headers.get("authorization"))
    )
    return (
        _web_trusted_session_enabled()
        or _web_session_token_valid(websocket.cookies.get(_WEB_SESSION_COOKIE))
        or bool(configured_token and supplied and secrets.compare_digest(supplied, configured_token))
    )






def _web_unlock_retry_after(client_id: str) -> int | None:
    limit, window = _web_unlock_rate_limit()
    now = time.time()
    attempts = [
        ts for ts in _WEB_UNLOCK_FAILURES.get(client_id, [])
        if now - ts < window
    ]
    _WEB_UNLOCK_FAILURES[client_id] = attempts
    if len(attempts) < limit:
        return None
    oldest = min(attempts)
    return max(1, int(window - (now - oldest)))


def _record_web_unlock_failure(client_id: str) -> None:
    _WEB_UNLOCK_FAILURES.setdefault(client_id, []).append(time.time())


def _unlock_web_session(passcode: str, *, client_id: str = "unknown") -> dict:
    configured = os.environ.get("ZF_WEB_PASSCODE", "")
    if not configured:
        return {
            "_status_code": 403,
            "ok": False,
            "status": "disabled",
            "reason": "remote passcode unlock disabled; set ZF_WEB_PASSCODE to enable it",
        }
    retry_after = _web_unlock_retry_after(client_id)
    if retry_after is not None:
        return {
            "_status_code": 429,
            "ok": False,
            "status": "rate_limited",
            "reason": f"too many failed passcode attempts; retry after {retry_after}s",
            "retry_after_seconds": retry_after,
        }
    if not secrets.compare_digest(passcode, configured):
        _record_web_unlock_failure(client_id)
        return {
            "_status_code": 403,
            "ok": False,
            "status": "unauthorized",
            "reason": "missing or invalid web passcode",
        }
    token = secrets.token_urlsafe(32)
    expires = time.time() + _web_session_ttl_seconds()
    _WEB_SESSIONS[token] = expires
    _WEB_UNLOCK_FAILURES.pop(client_id, None)
    return {
        "ok": True,
        "status": "unlocked",
        "_session_token": token,
        "session": _web_session_projection(token),
    }


def _web_session_token_valid(web_session_token: str | None) -> bool:
    return _web_session_expires_at(web_session_token) is not None


def _web_session_expires_at(web_session_token: str | None) -> str | None:
    if not web_session_token:
        return None
    now = time.time()
    for token, expires in list(_WEB_SESSIONS.items()):
        if expires <= now:
            _WEB_SESSIONS.pop(token, None)
    expires = _WEB_SESSIONS.get(web_session_token)
    if expires is None or expires <= now:
        _WEB_SESSIONS.pop(web_session_token, None)
        return None
    return datetime.fromtimestamp(expires, timezone.utc).isoformat()


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "0.0.0.0"} - {"0.0.0.0"})


def _is_loopback_host(host: str) -> bool:
    """Treat IPv4/IPv6 loopback and explicit `localhost` as loopback."""
    return host.strip().lower() in _LOOPBACK_HOSTS






def validate_trusted_session_host(host: str) -> None:
    """Refuse to enable trusted-session mutations on a non-loopback host.

    `ZF_WEB_TRUSTED_SESSION` bypasses token/passcode for every mutation.
    On a non-loopback bind that turns the dashboard into an unauthenticated
    mutation surface for any host on the network. Require a separate
    explicit override (`ZF_WEB_TRUSTED_SESSION_ALLOW_NONLOOPBACK=1`) for
    the rare deployments that intentionally combine the two.
    """
    if not _web_trusted_session_enabled():
        return
    if _is_loopback_host(host):
        return
    if _web_trusted_session_nonloopback_override():
        print(
            f"warning: ZF_WEB_TRUSTED_SESSION is enabled on non-loopback host {host}; "
            "any client on this network can mutate runtime state.",
            file=sys.stderr,
        )
        return
    raise RuntimeError(
        f"ZF_WEB_TRUSTED_SESSION is enabled but --host is {host!r}, "
        "which is not a loopback address. Either bind to 127.0.0.1, unset "
        "ZF_WEB_TRUSTED_SESSION, or set "
        "ZF_WEB_TRUSTED_SESSION_ALLOW_NONLOOPBACK=1 to explicitly allow this."
    )


def _web_mutation_mode() -> str:
    from zf.integrations.controller.access import request_authority
    authority = request_authority.get()
    if authority is not None:
        return "controller_session" if authority else "disabled"
    grant = current_grant.get()
    if grant is not None:
        return "local_account" if grant.writable else "disabled"
    if _web_action_token_configured():
        return "token"
    if _web_passcode_configured():
        return "passcode"
    if _web_trusted_session_enabled():
        return "trusted_local"
    return "disabled"


def _web_action_authorization_available() -> bool:
    return _web_mutation_mode() != "disabled"


def _web_mutation_auth_error(
    action_name: str,
    *,
    authorization: str | None,
    x_zf_web_token: str | None,
    web_session_token: str | None = None,
) -> dict | None:
    from zf.integrations.controller.access import request_authority
    if request_authority.get() is not None:
        return None if request_authority.get() else {
            '_status_code': 403, 'ok': False, 'status': 'unauthorized',
            'action': action_name, 'reason': 'current Gateway authorization required'}
    grant = current_grant.get()
    if grant is not None:
        return None if grant.writable else {"_status_code": 403, "ok": False, "status": "disabled", "action": action_name}
    configured_token = os.environ.get("ZF_WEB_ACTION_TOKEN", "")
    trusted_session = _web_trusted_session_enabled()
    passcode_session = _web_session_token_valid(web_session_token)
    if not configured_token and not trusted_session and not _web_passcode_configured():
        return {
            "_status_code": 403,
            "ok": False,
            "status": "disabled",
            "action": action_name,
            "reason": "mutation disabled; set ZF_WEB_ACTION_TOKEN, ZF_WEB_PASSCODE, or ZF_WEB_TRUSTED_SESSION=1 to enable controlled actions",
        }
    supplied = x_zf_web_token or _bearer_token(authorization)
    token_ok = bool(configured_token and supplied and secrets.compare_digest(supplied, configured_token))
    if not trusted_session and not passcode_session and not token_ok:
        return {
            "_status_code": 403,
            "ok": False,
            "status": "unauthorized",
            "action": action_name,
            "error_kind": "web_authorization",
            "inference": "not_started",
            "reason": "missing or invalid web action token/session",
        }
    return None


def _web_mutation_auth_response(
    action_name: str,
    *,
    request: Request,
    authorization: str | None,
    x_zf_web_token: str | None,
) -> JSONResponse | None:
    auth_error = _web_mutation_auth_error(
        action_name,
        authorization=authorization,
        x_zf_web_token=x_zf_web_token,
        web_session_token=_web_session_cookie(request),
    )
    if auth_error is None:
        return None
    return JSONResponse(
        auth_error,
        status_code=int(auth_error.pop("_status_code", 403)),
    )


async def _operator_io_socket(
    websocket: WebSocket,
    *,
    state_dir: Path,
    project_root: Path,
) -> None:
    if not _operator_websocket_authorized(websocket):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    manager = _operator_session_manager(state_dir, project_root=project_root)
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=400)

    def enqueue(data: bytes) -> None:
        def put() -> None:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(data)
            except asyncio.QueueFull:
                pass

        loop.call_soon_threadsafe(put)

    detach = manager.attach_raw_output(enqueue)

    async def send_output() -> None:
        for chunk in manager.raw_output_since(0, 400):
            await websocket.send_bytes(chunk)
        while True:
            chunk = await queue.get()
            await websocket.send_bytes(chunk)

    async def receive_input() -> None:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect()
            data = message.get("bytes")
            if data is None:
                text = message.get("text")
                if text is None:
                    continue
                data = text.encode("utf-8", errors="replace")
            manager.write_raw(data)

    sender = asyncio.create_task(send_output())
    receiver = asyncio.create_task(receive_input())
    try:
        done, pending = await asyncio.wait(
            {sender, receiver},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in done:
            task.result()
        for task in pending:
            task.cancel()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        detach()
        sender.cancel()
        receiver.cancel()


async def _operator_control_socket(
    websocket: WebSocket,
    *,
    state_dir: Path,
    project_root: Path,
) -> None:
    if not _operator_websocket_authorized(websocket):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    manager = _operator_session_manager(state_dir, project_root=project_root)

    async def send_state() -> None:
        session = _operator_session_status(state_dir, project_root=project_root)
        await websocket.send_json({"type": "state", "session": session})

    try:
        session = _operator_session_status(state_dir, project_root=project_root)
        await websocket.send_json({
            "type": "restore",
            "snapshot": "",
            "cols": session.get("cols") or 120,
            "rows": session.get("rows") or 30,
        })
        await send_state()
        while True:
            message = await websocket.receive_text()
            try:
                payload = json.loads(message)
            except json.JSONDecodeError:
                await websocket.send_json({
                    "type": "error",
                    "message": "invalid terminal control payload",
                })
                continue
            message_type = str(payload.get("type") or "")
            if message_type == "resize":
                result = manager.resize(
                    cols=int(payload.get("cols") or 120),
                    rows=int(payload.get("rows") or 30),
                )
                if not result.get("ok"):
                    await websocket.send_json({
                        "type": "error",
                        "message": result.get("reason") or result.get("status"),
                    })
                await send_state()
                continue
            if message_type == "stop":
                manager.stop(reason="web terminal stop requested")
                await websocket.send_json({"type": "exit", "code": None})
                await send_state()
                continue
            if message_type == "restore_complete":
                continue
            await websocket.send_json({
                "type": "error",
                "message": f"unknown terminal control message: {message_type}",
            })
    except WebSocketDisconnect:
        return










async def _tail_operator_output(
    state_dir: Path,
    *,
    project_root: Path,
    request: Request,
    cursor: int = 0,
) -> AsyncIterator[bytes]:
    """SSE generator for ephemeral Kanban operator PTY output."""
    manager = _operator_session_manager(state_dir, project_root=project_root)
    last_seq = max(cursor, 0)
    yield b": connected\n\n"
    while True:
        if await request.is_disconnected():
            return
        page = manager.output_since(cursor=last_seq, limit=200)
        chunks = page.get("chunks", []) if isinstance(page, dict) else []
        if chunks:
            for chunk in chunks:
                if not isinstance(chunk, dict):
                    continue
                seq = int(chunk.get("seq") or 0)
                if seq <= last_seq:
                    continue
                last_seq = seq
                safe_chunk = redact_obj(chunk)
                yield (
                    f"id: {seq}\n"
                    f"data: {json.dumps(safe_chunk, ensure_ascii=False)}\n\n"
                ).encode("utf-8")
        else:
            yield b": ping\n\n"
        await asyncio.sleep(0.25)












__all__ = ["create_app"]
