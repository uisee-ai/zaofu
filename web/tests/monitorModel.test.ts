import { currentExecutions, groupUsage, liveCounts, staleFleet } from "../src/components/agent-view/monitorModel.js";
import type { AgentSummary, MonitorUsage, UsageRow } from "../src/api/types.js";

const agent = (instance_id: string, props: Partial<AgentSummary> = {}) => ({
  instance_id, role_type: "worker", state: "running", ...props,
}) as AgentSummary;
const counts = liveCounts([
  agent("dev"), agent("dev"), agent("old", { stale: true }),
  agent("plan", { lifecycle_state: "stopped" }), agent("review", { attention_state: "needs_input" }),
  agent("idle", { lifecycle_state: "idle" }), agent("stuck", { attention_state: "silent" }),
  agent("lead", { agent_kind: "control" }), agent("web", { agent_kind: "web_surface" }),
]);
if (counts.running !== 1 || counts.waiting !== 1 || counts.idle !== 1 || counts.unknown !== 1) {
  throw new Error("Only distinct, non-stale worker instances belong in the live counts");
}

const rows = [
  { stage_id: "", role_instance: "a", total_tokens: 10 },
  { stage_id: "test", role_instance: "a", total_tokens: 5 },
  { stage_id: "test", role_instance: "b", total_tokens: 10 },
] as UsageRow[];
const stages = groupUsage(rows, "stage_id");
const workers = groupUsage(rows, "role_instance");
if (stages.total !== 25 || workers.total !== 25 || stages.groups[0].id !== "test"
    || stages.groups[1].id !== "" || workers.groups[0].id !== "a" || workers.groups[0].tokens !== 15) {
  throw new Error("Changing dimensions must conserve usage and preserve unknown groups");
}

if (!staleFleet([agent("operator", { agent_kind: "web_surface" }), agent("dev", { stale: true })])
    || staleFleet([]) || staleFleet([agent("dev"), agent("old", { stale: true })])) {
  throw new Error("Control surfaces cannot confirm that workers are live");
}
const binding = { instance_id: "dev", task_id: "T1", workflow_run_id: "R1", operation_id: "op",
  attempt_id: "a", started_at: "2026-12-14T05:00:00Z", waiting_since: "" };
const receipt = { ...binding, role_instance: "dev", stage_id: "build", total_tokens: 0,
  input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cache_creation_tokens: 0, cache_creation_1h_tokens: 0, sample_count: 1 };
const usage: MonitorUsage = { active_attempts: [binding], since: "", heartbeat_counts: [], heartbeat_start: "",
  unattributed_samples: 0, groups: [receipt, { ...receipt, role_instance: "other", total_tokens: 1 },
    { ...receipt, operation_id: "other", total_tokens: 2 }, { ...receipt, attempt_id: "old", total_tokens: 3 }] };
const active = [agent("dev", { task_id: "T1" })];
if (currentExecutions(active, usage)[0].tokens !== 0
    || currentExecutions(active, { ...usage, active_attempts: [binding, { ...binding, operation_id: "other" }] })[0].tokens !== null
    || currentExecutions([agent("dev", { task_id: "T2" })], usage)[0].tokens !== null
    || currentExecutions([agent("dev", { task_id: "T1", lifecycle_state: "idle" })], usage)[0].tokens !== null) {
  throw new Error("A reported zero must be distinguished from an absent or ambiguous attempt");
}
