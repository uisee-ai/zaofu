import { useEffect, useState } from "react";
import type { WorkflowRequestDetail } from "../../api/types";
import type { StudioGraph } from "./sdlcGraphModel";

// An unverified preview expires after one active workflow polling interval.
export const PREVIEW_MS = 8_000;

interface TaskSnapshot {
  schema_version: string;
  project_id: string;
  request_id: string;
  run_id: string;
  revision: number;
  proposal_digest: string;
  root_task_id: string;
  tasks: {
    id: string;
    title: string;
    status: string;
    blocked_by: string[];
    supersedes_task_ids: string[];
    started_at?: string;
    completed_at?: string;
  }[];
}

function canvas(row: TaskSnapshot): StudioGraph {
  return {
    // The task store does not establish an event cursor or an approval.
    scope: { ...rowScope(row), historical: false, source_seq: 0, head_seq: 0 },
    timeline: [], versions: [], edges: [],
    nodes: row.tasks.map(task => ({
      id: "task:" + task.id, kind: "task", label: task.title, status: task.status, views: ["workflow"],
      data: { task_id: task.id, actual: task, blocked_by: task.blocked_by, planned: { supersedes_task_ids: task.supersedes_task_ids } },
    })),
  };
}

function rowScope({ project_id, request_id, run_id, revision, proposal_digest }: TaskSnapshot) {
  return { project_id, request_id, run_id, revision, proposal_digest };
}

// The list may show titles while the event ledger is still decoding. A bound
// task snapshot makes the canvas usable without authorizing workflow actions.
export function useTaskCanvas(project: string, request: string, detail: WorkflowRequestDetail | null) {
  const [snapshot, set] = useState<{ root: string; graph: StudioGraph; expired?: boolean }>();
  const [read, setRead] = useState("");
  useEffect(() => {
    setRead("");
    set(undefined);
    if (!project || !request) return;
    const controller = new AbortController();
    // Give small task reads priority over the CPU-heavy event fold. Bound
    // this head start even if the server never returns the optional snapshot.
    const ready = () => { if (!controller.signal.aborted) setRead(request); };
    const timer = setTimeout(ready, 600);
    const expiry = setTimeout(() => {
      controller.abort();
      set(previous => previous && { ...previous, expired: true });
    }, PREVIEW_MS);
    const path = `/api/projects/${encodeURIComponent(project)}/workflow-requests/${encodeURIComponent(request)}/graph/tasks`;
    const expected = new URLSearchParams(location.search).get("expected_run");
    const reading = fetch(path, { signal: controller.signal, cache: "no-store", priority: "high" }).then(async response => {
      if (!response.ok || response.status === 204) return;
      const row: TaskSnapshot = await response.json();
      if (controller.signal.aborted || row?.schema_version !== "workflow-task-canvas.v1"
        || row.project_id !== project || row.request_id !== request || !row.run_id || (expected && expected !== row.run_id)
        || !row.proposal_digest || !Number.isSafeInteger(row.revision) || !Array.isArray(row.tasks) || !row.tasks.length
        || row.tasks.some(t => !t.id || typeof t.title !== "string" || typeof t.status !== "string"
          || !Array.isArray(t.blocked_by) || !Array.isArray(t.supersedes_task_ids))) return;
      set({ root: row.root_task_id, graph: canvas(row) });
    }).catch(() => { /* Optional on older servers. The normal detail and execution graph remain authoritative. */ });
    void reading.finally(() => { clearTimeout(timer); ready(); });
    return () => { clearTimeout(timer); clearTimeout(expiry); controller.abort(); };
  }, [project, request]);
  const scope = snapshot?.graph.scope;
  if (!scope || scope.project_id !== project || scope.request_id !== request) return { waiting: !!request && read !== request };
  if (detail && (scope.run_id !== (detail.links.run_id || detail.result.run_id)
    || scope.revision !== detail.result.revision || scope.proposal_digest !== detail.result.proposal_digest)) return { waiting: false };
  return { waiting: false, snapshot };
}
