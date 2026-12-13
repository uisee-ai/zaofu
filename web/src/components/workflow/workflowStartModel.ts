import type { ActionResponse, WorkflowRequestDetail } from "../../api/types";

export function workflowStartActions(detail: WorkflowRequestDetail): { action: string; payload: Record<string, unknown> }[] {
  const { result: request, proposal, lifecycle, links } = detail;
  const proposalRef = request.proposal_ref as Record<string, unknown> | undefined;
  const digest = String(request.proposal_digest || "");
  if (detail.prd_blocker || request.run_id || request.status !== "proposed" || proposal.approval_status !== "approvable" || !digest || !proposalRef?.ref
    || lifecycle.submitted || links.run_id) return [];
  const reviewId = detail.prd_review_event_id;
  const binding = { request_id: request.request_id, proposal_ref: proposalRef, proposal_digest: digest,
    ...(reviewId && { prd_review_event_id: reviewId }) };
  const key = `web-submit-${encodeURIComponent(String(request.request_id))}-${encodeURIComponent(digest)}`;
  const actions = [];
  // Replay exact apply to finish an interrupted checkpoint and detect drift.
  if (proposal.change_mode === "config_change") {
    if (!(proposal.validation_result_ref as Record<string, unknown> | undefined)?.ref) return [];
    actions.push({ action: "workflow-config-apply", payload: {
      establish_delivery_baseline: true,
      ...binding, proposal_id: proposal.proposal_id, validation_result_ref: proposal.validation_result_ref,
      // The service derives its stable Apply key from the proposal digest.
      // Leave HTTP retries fresh so they revalidate instead of replaying a cached response.
      approval_ref: `web:workflow-proposal:${request.request_id}:${digest}`,
    } });
  }
  actions.push({ action: "workflow-submit", payload: {
    ...binding, intake_ref: String(links.intake_ref || ""), kind: request.kind, allow_missing_env: true,
    idempotency_key: reviewId ? key + "-" + encodeURIComponent(reviewId) : key,
  } });
  return actions;
}

export async function startWorkflow(
  detail: WorkflowRequestDetail,
  onAction: (action: string, payload: Record<string, unknown>) => Promise<ActionResponse>,
  onApplied?: () => void,
): Promise<ActionResponse> {
  const actions = workflowStartActions(detail);
  if (!actions.length) throw new Error("This proposal is not ready to start. Refresh and resolve its blockers.");
  let result: ActionResponse;
  for (const step of actions) {
    result = await onAction(step.action, step.payload);
    if (!result.ok || result.status === "duplicate_pending" || result.status === "interrupted_by_server_restart") {
      return { ...result, ok: false };
    }
    if (step.action === "workflow-config-apply") {
      if (!["completed", "applied"].includes(result.status)) {
        return { ...result, ok: false, reason: result.reason || "Configuration apply is not confirmed. Refresh before retrying." };
      }
      onApplied?.();
    }
  }
  return result!;
}
