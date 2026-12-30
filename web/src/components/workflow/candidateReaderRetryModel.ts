import type { CandidateReaderRetry, WorkflowRequestDetail } from "../../api/types";

export function reviewedRetryPayload(
  requestId: string, reviewed: CandidateReaderRetry, latest: WorkflowRequestDetail, reason: string,
) {
  const retry = latest.candidate_reader_retry;
  if (!reason.trim() || !retry || !latest.ok || latest.lifecycle.terminal || latest.result.request_id !== requestId
    || latest.links.run_id !== reviewed.run_id || latest.lifecycle.run_id !== reviewed.run_id
    || !reviewed.failure_event_id || !reviewed.candidate_event_id || !reviewed.target_commit
    || retry.run_id !== reviewed.run_id || retry.failure_event_id !== reviewed.failure_event_id
    || retry.candidate_event_id !== reviewed.candidate_event_id || retry.target_commit !== reviewed.target_commit
    || retry.stage_id !== reviewed.stage_id) return null;
  return {
    workflow_run_id: retry.run_id,
    repaired_failure_event_id: retry.failure_event_id,
    approval_ref: "web:reader-retry:" + retry.failure_event_id,
    idempotency_key: "web-reader-retry-" + retry.failure_event_id,
    reason: reason.trim(),
  };
}
