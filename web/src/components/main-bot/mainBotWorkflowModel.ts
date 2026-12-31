import type { MainBotWorkflowPreviewResponse } from "../../api/mainBotClient";
import type { WorkflowRequestDetail } from "../../api/types";
import type { MainBotWorkflowPreviewTarget } from "./types";

export interface ChatWorkflowScope {
  projectId: string;
  conversationId: string;
  threadId: string;
}

export function belongsToChat(origin: unknown, scope: ChatWorkflowScope) {
  if (!origin || typeof origin !== "object") return false;
  const binding = origin as Record<string, unknown>;
  return binding.surface === "kanban_agent"
    && binding.project_id === scope.projectId
    && binding.conversation_id === scope.conversationId
    && binding.thread_key === scope.threadId;
}

// Preparation may have a request but no PRD revision or admitted run.
// A run_id from the original chat turn must never become an expected_run.
export function preparationRequestId(action: string, response: { request_id?: string; run_id?: string }) {
  return (action === "idea-to-product" || action === "workflow-request") && typeof response.request_id === "string"
    ? response.request_id.trim() : "";
}

export function preparationLabel(status: string) {
  switch (status) {
    case "synthesis_queued":
    case "synthesis_running": return "Preparing workflow plan";
    case "clarifying": return "Clarify requirements";
    case "preparation_failed":
    case "preparation_blocked": return "Review preparation issue";
    default: return "";
  }
}

export function workflowWaitLabel(phase: string | undefined, workspaceHeld: boolean) {
  if (phase === "waiting_human") return "Waiting for your input";
  if (phase === "waiting" && workspaceHeld) return "Waiting for workspace";
  return "";
}

export function prepareWorkflowPayload(
  scope: ChatWorkflowScope,
  target: MainBotWorkflowPreviewTarget,
  preview: MainBotWorkflowPreviewResponse,
): Record<string, unknown> {
  if (!preview.can_prepare_request || preview.preflight !== "ready" || preview.prd_blocker
    || preview.request_id || preview.run_id || preview.preflight_errors?.length || preview.ok === false
    || (target.configDigest && target.configDigest !== preview.route.config_digest)
    || preview.preview_mode !== "static_route" || preview.project_id !== scope.projectId
    || !preview.route.route_id || preview.route.route_id !== target.routeId
    || (target.taskId && (preview.task_id !== target.taskId || !preview.task_contract_digest))) {
    throw new Error("Workflow preview is out of date. Refresh it before preparing.");
  }
  // Only forward route inputs. Actor, task binding and origin come from the current review.
  const parameters: Record<string, unknown> = {};
  for (const field of ["source_root", "target_root", "backend", "lanes", "strictness", "prd_readiness",
    "plan_mode", "skip_scan", "change_surface", "plan_review", "source_ref", "source_digest", "prd_revision"]) {
    if (target.parameters?.[field] !== undefined) parameters[field] = target.parameters[field];
  }
  return {
    ...parameters,
    project_id: scope.projectId,
    conversation_id: scope.conversationId,
    thread_key: scope.threadId,
    task_id: preview.task_id || undefined,
    task_contract_digest: preview.task_contract_digest,
    prepare_workflow: Boolean(preview.task_id),
    kind: preview.route.kind || preview.kind,
    pattern_id: preview.route.entry_pattern_id || undefined,
    objective: preview.objective || target.objective || target.title,
    allow_missing_env: true,
    ...(preview.task_contract_digest && {
      idempotency_key: "chat-prepare-" + encodeURIComponent(JSON.stringify([
        scope.projectId, scope.conversationId, scope.threadId, preview.task_id,
        preview.task_contract_digest, preview.route.route_id, preview.route.config_digest,
      ])),
    }),
  };
}

export function checkWorkflowReview(
  preview: MainBotWorkflowPreviewResponse,
  detail: WorkflowRequestDetail,
  scope: ChatWorkflowScope,
) {
  if (!preview.proposal_digest || detail.result.proposal_digest !== preview.proposal_digest
    || detail.result.request_id !== preview.request_id
    || String(detail.result.revision) !== preview.revision
    || !belongsToChat(detail.result.origin_binding, scope)) {
    throw new Error("The workflow or its origin changed. Refresh and review before submitting.");
  }
}

export function openChatWorkflow(onOpenPage: (page: string) => void, requestId: string, runId?: string) {
  const url = new URL(window.location.href);
  url.searchParams.set("request", requestId);
  if (runId) url.searchParams.set("expected_run", runId);
  else url.searchParams.delete("expected_run");
  window.history.replaceState(null, "", url);
  onOpenPage("workflows");
}

function entries(value: unknown): value is string[] {
  return Array.isArray(value) && value.length > 0
    && value.every(row => typeof row === "string" && !!row.trim());
}

// Only shorten navigation. The same proposal, policy and authenticated submit apply.
export function simpleDelivery(detail: WorkflowRequestDetail, scope: ChatWorkflowScope, request: string, task: string) {
  const { result, requirement, proposal, lifecycle, links } = detail;
  if (!detail.ok || !detail.light_delivery || (!task && result.kind !== "issue") || !request || detail.prd_blocker
    || !belongsToChat(result.origin_binding, scope) || result.request_id !== request || result.task_id !== task
    || result.status !== "proposed" || result.revision == null || !result.proposal_digest
    || result.proposal_digest !== proposal.proposal_digest || proposal.approval_status !== "approvable"
    || proposal.risk_class !== "parameter_only" || proposal.change_mode !== "run_parameters_only"
    || !Array.isArray(proposal.blockers) || proposal.blockers.length || detail.previous_proposal
    || lifecycle.submitted || links.run_id || result.run_id || !links.intake_ref
    || !result.proposal_ref || !(result.proposal_ref as Record<string, unknown>).ref
    || typeof requirement.objective !== "string" || !requirement.objective.trim()
    || !entries(requirement.scope) || requirement.scope.length > 3 || !entries(requirement.acceptance)
    || requirement.scope.some(path => /(^\/|[\\*?]|(^|\/)\.\.?($|\/)|\/$)/.test(path))
    || (requirement.open_questions != null && (!Array.isArray(requirement.open_questions)
      || requirement.open_questions.length))) return null;
  return { objective: requirement.objective, paths: requirement.scope, criteria: requirement.acceptance };
}
