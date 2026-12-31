import { translate } from "../src/lib/uiMessages.js";
import { preparationLabel, preparationRequestId, workflowWaitLabel, simpleDelivery, belongsToChat, checkWorkflowReview, prepareWorkflowPayload } from "../src/components/main-bot/mainBotWorkflowModel.js";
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
for (const change of [
  { ok: false }, { project_id: "other" }, { preflight: "blocked" }, { preflight_errors: ["missing input"] },
  { prd_blocker: "revision changed" }, { can_prepare_request: false }, { request_id: "R" }, { run_id: "running" },
  { task_id: "other" }, { task_contract_digest: "" }, { route: { ...preview.route, config_digest: "B" } },
  { route: { ...preview.route, route_id: "research:fixed" } },
]) {
  let rejected = false;
  try {
    prepareWorkflowPayload(chat, { ...target, configDigest: "A" }, { ...preview, ...change } as MainBotWorkflowPreviewResponse);
  } catch { rejected = true; }
  if (!rejected) throw new Error("Accepted an unsafe plan preview " + JSON.stringify(change));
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

const prepared = {
  ok: true, light_delivery: true,
  result: { ...result, status: "proposed", task_id: "T", proposal_ref: { ref: "plan" } },
  proposal: { proposal_digest:"current", blockers:[], risk_class:"parameter_only",
    change_mode:"run_parameters_only", approval_status:"approvable" },
  requirement: { objective:"Accept a coupon", scope:["index.html"], acceptance:["Show the total"] },
  links: { intake_ref:"intake" }, lifecycle:{},
};
const brief = (change: object) => simpleDelivery({...prepared, ...change} as unknown as WorkflowRequestDetail, chat, "R", "T");
if (brief({})?.paths[0] !== "index.html") throw new Error("Prepared scoped delivery did not offer a shortcut");
for (const change of [
  {light_delivery:false}, {prd_blocker:"missing"}, {previous_proposal:{}}, {lifecycle:{submitted:true}},
  ...[{proposal_digest:"old"}, {blockers:["gate"]}, {risk_class:"elevated"}, {change_mode:"config_change"}]
    .map(delta=>({proposal:{...prepared.proposal, ...delta}})),
  ...[{origin_binding:{}}, {task_id:"other"}, {request_id:"other"}, {run_id:"existing"}, {proposal_ref:{}}]
    .map(delta=>({result:{...prepared.result, ...delta}})),
  ...[{acceptance:[]}, {open_questions:["Which ferry?"]}, {scope:["*"]}, {scope:["../"]}, {scope:["a","b","c","d"]}]
    .map(delta=>({requirement:{...prepared.requirement, ...delta}})),
]) if (brief(change)) throw new Error("Ambiguous or stale brief was offered");


const issue = { ...prepared, result:{ ...prepared.result, task_id:"", kind:"issue" } };
if (!simpleDelivery(issue as unknown as WorkflowRequestDetail, chat, "R", "")
  || simpleDelivery({...issue, result:{...issue.result, kind:"prd"}} as unknown as WorkflowRequestDetail, chat, "R", "")) {
  throw new Error("Only a confirmed unbound issue may use its request in place of a task");
}

// A request is visible even before a task document or a workflow run exists.
for (const action of ["idea-to-product", "workflow-request"]) {
  if (preparationRequestId(action, {request_id:"R", run_id:"chat-turn"}) !== "R"
    || preparationRequestId(action, {run_id:"chat-turn"}) || preparationRequestId(action, {request_id:"  "})) {
    throw new Error("Preparation must be linked to the actual workflow request");
  }
}
if (preparationRequestId("create-task", {request_id:"R"}) || preparationRequestId("workflow-start", {request_id:"R"})) {
  throw new Error("Starting or creating a task owns its existing receipt");
}
for (const [status, en, zh] of [
  ["synthesis_running", "Preparing workflow plan", "正在准备执行方案"],
  ["synthesis_queued", "Preparing workflow plan", "正在准备执行方案"],
  ["clarifying", "Clarify requirements", "补充需求信息"],
  ["preparation_failed", "Review preparation issue", "查看方案准备问题"],
  ["preparation_blocked", "Review preparation issue", "查看方案准备问题"],
]) {
  const label = preparationLabel(status);
  if (label !== en || translate(label, "zh-CN") !== zh) throw new Error("Missing preparation label " + status);
}
for (const status of ["proposed", "submitted", "completed", "unknown"]) {
  if (preparationLabel(status)) throw new Error("Stale preparation receipt for " + status);
}
const waiting = workflowWaitLabel("waiting", true);
if (waiting !== "Waiting for workspace" || translate(waiting, "zh-CN") !== "等待工作区释放"
  || workflowWaitLabel("waiting_human", true) !== "Waiting for your input"
  || workflowWaitLabel("running", true) || workflowWaitLabel("completed", true)
  || workflowWaitLabel("waiting", false)) throw new Error("Misattributed stage handoff");
