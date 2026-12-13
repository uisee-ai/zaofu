import type { AgentSummary, UsageRow } from "../../api/types";
import { agentClassLabel } from "../../app/cockpitModel.js";

export function liveCounts(agents: AgentSummary[]) {
  const seen = new Set<string>();
  const result = { running: 0, waiting: 0, idle: 0, unknown: 0 };
  for (const agent of agents) {
    if (agent.stale || agentClassLabel(agent) !== "worker" || !agent.instance_id || seen.has(agent.instance_id)) continue;
    const status = agent.lifecycle_state || agent.runtime_state || agent.state;
    if (["stopped", "stopping", "failed", "crashed", "suspended", "completed", "completed_verified", "dormant", "archived"].includes(status)) continue;
    seen.add(agent.instance_id);
    const signals = [agent.attention_state, agent.runtime_state, agent.state, status];
    if (signals.some(s => s && ["silent", "stuck", "drift", "disconnected", "lost"].includes(s))) result.unknown++;
    else if (signals.some(s => s && ["needs_input", "input_required", "waiting", "blocked", "needs_approval"].includes(s))) result.waiting++;
    else if (["running_task", "running", "working", "busy", "in_progress"].includes(status)) result.running++;
    else if (status === "idle") result.idle++;
    else result.unknown++;
  }
  return result;
}

export function groupUsage(rows: UsageRow[], field: "role_instance" | "stage_id") {
  const groups = new Map<string, { id: string; tokens: number; rows: UsageRow[] }>();
  let total = 0;
  for (const row of rows) {
    const id = row[field];
    const group = groups.get(id) ?? { id, tokens: 0, rows: [] };
    group.tokens += row.total_tokens;
    total += row.total_tokens;
    group.rows.push(row);
    groups.set(id, group);
  }
  return { total, groups: [...groups.values()].sort((a, b) => b.tokens - a.tokens) };
}
