import { workflowRecoveryPayload, startWorkflow, workflowStartActions } from "../src/components/workflow/workflowStartModel.js";
import type { ActionResponse, WorkflowRequestDetail } from "../src/api/types.js";

const detail = { result: { request_id: "R", status: "proposed", proposal_digest: "digest", proposal_ref: { ref: "proposal" }, kind: "issue" },
  proposal: { approval_status: "approvable", change_mode: "config_change", validation_result_ref: { ref: "validation" }, proposal_id: "P" },
  lifecycle: {}, links: { intake_ref: "intake" } } as unknown as WorkflowRequestDetail;
const calls: string[] = [];
const ok = (action: string) => ({ ok: true, status: action === "workflow-config-apply" ? "completed" : "accepted", action }) as ActionResponse;
await startWorkflow(detail, async (action, payload) => {
  if (payload.proposal_digest !== "digest") throw new Error("Start must bind one proposal across both actions");
  if (action === "workflow-config-apply" && payload.establish_delivery_baseline !== true) throw new Error("Start must establish the approved config baseline");
  calls.push(action); return ok(action);
});
if (calls.join() !== "workflow-config-apply,workflow-submit") throw new Error("Apply must precede submit");
calls.length = 0;
const failed = await startWorkflow(detail, async action => { calls.push(action); return { ...ok(action), ok: false }; });
if (failed.ok || calls.join() !== "workflow-config-apply") throw new Error("Failed apply must never submit");
const applied = { ...detail, lifecycle: { config_applied: true } } as WorkflowRequestDetail;
if (workflowStartActions(applied).map(x => x.action).join() !== "workflow-config-apply,workflow-submit") throw new Error("Retry must revalidate exact apply before submitting");
if (workflowStartActions(applied)[0].payload.idempotency_key) throw new Error("HTTP retries must not bypass config revalidation using a cached action response");
if (workflowStartActions(applied)[0].payload.proposal_digest !== "digest") throw new Error("Retry must retain the exact Apply identity");
for (const blocked of [
  { ...detail, proposal: { ...detail.proposal, approval_status: "blocked" } },
  { ...detail, lifecycle: { submitted: true } },
  { ...detail, links: { run_id: "run" } },
]) {
  if (workflowStartActions(blocked as WorkflowRequestDetail).length) throw new Error("Blocked or submitted preview cannot start");
}
const submit = workflowStartActions(detail)[1].payload;
if (!submit.idempotency_key || submit.idempotency_key !== workflowStartActions(applied)[1].payload.idempotency_key) {
  throw new Error("Retry after applying the same reviewed configuration must keep the submission key");
}
if (submit.idempotency_key === workflowStartActions({ ...detail, result: { ...detail.result, proposal_digest: "new" } })[1].payload.idempotency_key) {
  throw new Error("Different proposals must not reuse submission receipts");
}
calls.length = 0;
await startWorkflow(detail, async action => { calls.push(action); return { ...ok(action), status: "duplicate_pending" }; });
if (calls.join() !== "workflow-config-apply") throw new Error("Pending config changes must not advance to submission");

for (const status of ["accepted", "running", "queued", "interrupted_by_server_restart"]) {
  calls.length = 0;
  const pending = await startWorkflow(detail, async action => { calls.push(action); return { ...ok(action), status }; });
  if (pending.ok || calls.join() !== "workflow-config-apply") throw new Error("Unconfirmed apply cannot submit: " + status);
}

const reviewed = { ...detail, prd_review_event_id: "review/3" };
const actions = workflowStartActions(reviewed);
if (!actions.every(item => item.payload.prd_review_event_id === "review/3")) throw new Error("Both actions must bind PRD approval");
if (actions[1].payload.idempotency_key !== "web-submit-R-digest-review%2F3") throw new Error("Bind retry key to the exact approval");
if (workflowStartActions({ ...reviewed, prd_review_event_id: "restored" })[1].payload.idempotency_key === actions[1].payload.idempotency_key) {
  throw new Error("Restored PRD must not replay a prior disallowed submit");
}

const receipts: string[] = [];
let appliedCount = 0;
for (const retry of [false, true]) {
  const result = await startWorkflow(retry ? { ...reviewed, lifecycle: { config_applied: true } } : reviewed, async (action, payload) => {
    if (action === "workflow-config-apply") return ok(action);
    receipts.push(String(payload.idempotency_key));
    return { ...ok(action), ok: retry, status: retry ? "accepted" : "rejected" };
  }, () => { appliedCount++; });
  if (result.ok !== retry) throw new Error("An apply receipt alone cannot mark the workflow submitted");
}
if (appliedCount !== 2 || receipts.length !== 2 || new Set(receipts).size !== 1) {
  throw new Error("Retry must revalidate config and reuse a single submission identity");
}

const blocked = { ...reviewed, result: { ...detail.result, status: "requested" },
  lifecycle: { submitted: true, runtime_start_failed: true, runtime_start_failure_event_id: "event-1" } };
const recovery = workflowRecoveryPayload(blocked);
if (recovery?.idempotency_key !== "web-recover-event-1" || recovery.proposal_digest !== "digest"
    || recovery.prd_review_event_id !== "review/3" || workflowStartActions(blocked).length) {
  throw new Error("A saved submission must retry its exact proposal without reapplying configuration");
}
const orphan = { ...blocked, lifecycle: { ...blocked.lifecycle, runtime_start_failure_event_id: "",
  runtime_start_recovery_event_id: "launch-2" } };
if (workflowRecoveryPayload(orphan)?.idempotency_key !== "web-recover-launch-2"
    || workflowRecoveryPayload({ ...orphan, lifecycle: { ...orphan.lifecycle, run_started: true } })) {
  throw new Error("A lost launcher may only recover the original unconsumed submission");
}
for (const delta of [{ run_started: true }, { terminal: "run.failed" }, { submitted: false },
  { runtime_start_failed: false }, { runtime_start_failure_event_id: "" }]) {
  if (workflowRecoveryPayload({ ...blocked, lifecycle: { ...blocked.lifecycle, ...delta } })) {
    throw new Error("Retry requires the current unconsumed submission and its failed launch");
  }
}
if (workflowRecoveryPayload({ ...blocked, prd_blocker: "Changed" }) || workflowRecoveryPayload(detail)) {
  throw new Error("An unresolved approval cannot resume a runtime");
}
