import { belongsToChat, checkWorkflowReview, prepareWorkflowPayload } from "../src/components/main-bot/mainBotWorkflowModel.js";
import type { MainBotWorkflowPreviewResponse } from "../src/api/mainBotClient.js";
import type { WorkflowRequestDetail } from "../src/api/types.js";

const chat = { projectId: "project", conversationId: "conversation", threadId: "orders" };
const origin = { surface: "kanban_agent", project_id: "project", conversation_id: "conversation", thread_key: "orders" };
if (!belongsToChat(origin, chat)) throw new Error("Cannot restore the original chat's request");
for (const field of Object.keys(origin)) {
  if (belongsToChat({ ...origin, [field]: "other" }, chat)) throw new Error("A different origin leaked into this chat");
}
const target = { routeId: "delivery:prd", taskId: "T", parameters: {
  actor: "other", thread_key: "other", project_id: "other", task_id: "other", task_input_binding: { id: "other" },
  source_ref: "prd.md", skip_scan: true,
} };
const preview = {
  project_id: "project", preview_mode: "static_route", can_prepare_request: true, preflight: "ready",
  route: { route_id: target.routeId, kind: "prd", config_digest: "A" }, task_id: "T", task_contract_digest: "B",
  objective: "Fix the amount",
} as MainBotWorkflowPreviewResponse;
const first = prepareWorkflowPayload(chat, target, preview);
if (first.actor || first.task_input_binding || first.task_id !== "T" || first.project_id !== "project"
  || first.thread_key !== "orders" || first.task_contract_digest !== "B" || !first.prepare_workflow
  || first.source_ref !== "prd.md" || !first.skip_scan) throw new Error("Workflow is missing reviewed inputs or its true origin");
if (!first.idempotency_key || first.idempotency_key !== prepareWorkflowPayload(chat, target, preview).idempotency_key
  || first.idempotency_key === prepareWorkflowPayload(chat, target, { ...preview, task_contract_digest: "C" }).idempotency_key) {
  throw new Error("Preparation must replay only the same task version");
}
const reviewed = { ...preview, request_id: "R", revision: "2", proposal_digest: "current" };
const result = { request_id: "R", revision: 2, proposal_digest: "current", origin_binding: origin };
checkWorkflowReview(reviewed, { result } as unknown as WorkflowRequestDetail, chat);
for (const change of [{ request_id: "other" }, { revision: 3 }, { proposal_digest: "other" }, { origin_binding: {} }]) {
  let rejected = false;
  try { checkWorkflowReview(reviewed, { result: { ...result, ...change } } as unknown as WorkflowRequestDetail, chat); }
  catch { rejected = true; }
  if (!rejected) throw new Error("A changed workflow cannot reuse the previous confirmation");
}
console.log("Main Agent workflow scope, review and retry checks passed");
