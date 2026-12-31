import assert from "node:assert/strict";
import type { WorkflowRequestDetail } from "../src/api/types.js";
import { reviewedRetryPayload } from "../src/components/workflow/candidateReaderRetryModel.js";

const reviewed = { run_id: "run-1", stage_id: "verify", failure_event_id: "evt-failed",
  candidate_event_id: "evt-frozen", target_commit: "a".repeat(40), reason: "Browser unavailable" };
const detail: WorkflowRequestDetail = {
  ok: true, status: "running", result: { request_id: "request-1" }, links: { run_id: reviewed.run_id },
  lifecycle: { run_id: reviewed.run_id }, candidate_reader_retry: reviewed,
  operation: {}, proposal: {}, requirement: {}, artifacts: {},
};
const confirm = (latest: WorkflowRequestDetail, note = " Browser restored ") =>
  reviewedRetryPayload("request-1", reviewed, latest, note);
const body = confirm(detail);
assert.deepEqual(body, {
  workflow_run_id: "run-1", repaired_failure_event_id: "evt-failed", approval_ref: "web:reader-retry:evt-failed",
  idempotency_key: "web-reader-retry-evt-failed", reason: "Browser restored",
});
assert.equal(confirm(detail)?.idempotency_key, body.idempotency_key);
assert.equal(confirm(detail, "  "), null);
for (const change of [
  { ok: false }, { candidate_reader_retry: null }, { lifecycle: { ...detail.lifecycle, terminal: "run.completed" } },
  { result: { request_id: "another" } }, { links: { run_id: "another" } }, { lifecycle: { run_id: "another" } },
]) assert.equal(confirm({ ...detail, ...change }), null);
for (const key of ["failure_event_id", "candidate_event_id", "target_commit", "run_id", "stage_id"]) {
  assert.equal(confirm({ ...detail, candidate_reader_retry: { ...reviewed, [key]: "changed" } }), null);
}
