import type { SdlcGraph, SdlcNode } from "../src/components/workflow/sdlcGraphModel";
import type { LoopViewProjection } from "../src/api/types";

export function studioFixture() {
  const run = "run-42", request = "request-42", project = "ui-review";
  const time = (seq: number) => new Date(Date.UTC(2026, 11, 26, 12, seq)).toISOString();
  const event = (seq: number, type: string, task_id = "", payload: Record<string, unknown> = {}) =>
    ({ seq, id: "evt-" + seq, type, task_id, ts: time(seq), origin: "kernel", payload });
  const create = (seq: number, id: string, blocked_by: string[]) =>
    event(seq, "task.created", id, { task: { blocked_by, contract: { scope: ["one"] } } });
  const extra = event(9, "task_map.admitted", "", {
    task_ids: ["C-R1"], pdd_id: "ROOT", task_map_ref: "plan2", task_map_digest: "dg2",
  });
  const timeline = [
    create(1, "A", []), create(2, "B", ["A"]), create(3, "C", ["B"]),
    event(4, "task_map.admitted", "", { task_ids: ["A", "B", "C"], task_map_digest: "dg1" }),
    create(5, "C-R1", ["B"]), event(6, "task.superseded", "C"),
    event(7, "task.updated", "C-R1", { updates: { blocked_by: ["A"] } }),
    event(10, "task.pipeline.generation.admitted"), event(11, "task.attempt.started", "C-R1"),
    event(12, "workflow.operation.started", "C-R1"), event(13, "workflow.operation.settled", "C-R1"),
    event(14, "workflow.operation.settled", "C-R1"), event(15, "task.attempt.failed", "C-R1"),
    event(16, "task.contract.update", "B", { contract_authority_sequence: 1 }),
    event(17, "task.contract.update", "B", { contract_authority_sequence: 2,
      reopened_from_terminal: true, contract: { scope: ["two"], behavior: "updated contract" } }),
    event(18, "task_map.admitted", "", { task_ids: ["B"], task_map_digest: "dg3" }),
  ];
  const task = (id: string, blocked_by: string[]): SdlcNode => ({
    id: "task:" + id, kind: "task", label: "Work " + id, status: id === "C" ? "cancelled" : "done",
    views: [], data: { task_id: id, blocked_by, planned: id === "C-R1" ? { payload: { supersedes_task_ids: ["C"] } } : {} },
  });
  const op = (id: string, last: number): SdlcNode => ({
    id, kind: "operation", label: id, status: "failed", views: [], data: { task_id: "C-R1",
      task_pipeline_stage: id, role_instance: id + "-lane", started_at: time(12), finished_at: time(last),
      workflow_run_id: run, started_event_id: "evt-12", last_event_id: "evt-" + last },
  });
  const graph: SdlcGraph = {
    scope: { project_id: project, request_id: request, revision: 1, run_id: run, historical: false,
      proposal_digest: "dg", source_seq: 18, head_seq: 18 },
    nodes: [task("A", []), task("B", ["A"]), task("C", ["B"]), task("C-R1", ["A"]), op("verify", 13), op("integration", 14)],
    versions: [4, 10, 18].map((seq, i) => ({ admitted: true, seq, ref: "plan" + (i + 1),
      digest: "dg" + (i + 1), event_id: "evt-" + seq })),
    timeline, capabilities: {}, edges: [], diagnostics: [], plans: [],
    analysis: { intervals: [], critical_path: { status: "", node_ids: [], duration_ms: null, method: "" } },
  };
  const loop = { project_id: project, run: { run_id: run }, timeline: { tasks: [{ id: "C-R1", attempts: [
    { started_ts: time(11), attempt_id: "try1", terminal: { seq: 15, ts: time(15), type: "task.attempt.failed" } },
  ] }] } } as LoopViewProjection;
  const ending = { ...timeline.find(e => e.seq === 15)!, causation_id: "evt-13" };
  return { project, run, request, graph, loop, extra, ending, records: [...timeline, extra] };
}
