import type { Task, TaskDetail } from "../../api/types";

export function taskWorkflow(task: Task, detail?: TaskDetail | null) {
  const execution = detail?.execution ?? task.task_card?.execution;
  const binding = detail?.task.execution_binding;
  const pinned = binding && typeof binding === "object" ? binding as Record<string, unknown> : {};
  const request = typeof pinned.request_id === "string" ? pinned.request_id : "";
  const run = typeof pinned.workflow_run_id === "string" ? pinned.workflow_run_id : "";
  if ((request && execution?.request_id && request !== execution.request_id) ||
      (run && execution?.workflow_run_id && run !== execution.workflow_run_id)) {
    return { requestId: request, runId: run, conflict: true };
  }
  return {
    requestId: request || execution?.request_id,
    runId: run || execution?.workflow_run_id || detail?.fanout?.workflow_run_id || task.fanout?.workflow_run_id,
  };
}

// A run ID survives retries and archival. Its presence alone says nothing about run activity.
export function matchingWorkflow(task: Task, requests: Record<string, unknown>[] = [], detail?: TaskDetail | null) {
  const { requestId, runId, conflict } = taskWorkflow(task, detail);
  if (conflict || (!requestId && !runId)) return;
  const item = requests.find(r => r.task_id === task.id && (!requestId || r.request_id === requestId)
    && (!runId || r.run_id === runId));
  if (!item || typeof item.request_id !== "string" || !item.request_id || typeof item.run_id !== "string" || !item.run_id) return;
  return {
    requestId: item.request_id,
    runId: item.run_id,
    status: String(item.activity_phase || item.status || ""),
    revision: typeof item.revision === "number" ? item.revision : undefined,
  };
}
