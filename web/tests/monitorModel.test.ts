import { groupUsage, liveCounts } from "../src/components/agent-view/monitorModel.js";
import type { AgentSummary, UsageRow } from "../src/api/types.js";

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
