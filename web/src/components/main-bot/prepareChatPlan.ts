import { postAction } from "../../api/client";
import { previewMainBotWorkflow, type MainBotWorkflowPreviewResponse } from "../../api/mainBotClient";
import { prepareWorkflowPayload, type ChatWorkflowScope } from "./mainBotWorkflowModel";
import type { MainBotWorkflowPreviewTarget } from "./types";

// The dialog and the in-chat shortcut create the same idempotent request.
// Only a separate review of the returned proposal can start execution.
export async function prepareChatPlan(
  scope: ChatWorkflowScope,
  target: MainBotWorkflowPreviewTarget,
  preview: MainBotWorkflowPreviewResponse,
) {
  const payload = prepareWorkflowPayload(scope, target, preview);
  const result = await postAction("workflow-request", payload, scope.projectId, scope.threadId);
  if (!result.ok || result.status === "duplicate_pending") {
    throw new Error(result.reason || result.status || "Failed to prepare workflow request");
  }
  const id = (result as { request_id?: unknown }).request_id;
  if (typeof id !== "string" || !id) {
    throw new Error("Missing workflow request ID. Check this chat's workflows before retrying.");
  }
  return id;
}

export function previewChatPlan(projectId: string, target: MainBotWorkflowPreviewTarget) {
  return previewMainBotWorkflow(projectId, {
    request_id: target.requestId || undefined,
    route_id: target.routeId || undefined,
    task_id: target.taskId || undefined,
    objective: target.objective || undefined,
    parameters: target.parameters || undefined,
    config_digest: target.configDigest || undefined,
  });
}
