import type { AgentSummary, MonitorAttempt, MonitorUsage, UsageRow } from "../../api/types";
import { agentClassLabel } from "../../app/cockpitModel.js";

export type LiveState = "running" | "waiting" | "idle" | "unknown";

export function staleFleet(agents: AgentSummary[]) {
  const workers = agents.filter(agent => agentClassLabel(agent) === "worker");
  return agents.length > 0 && (workers.length ? workers : agents).every(agent => agent.stale);
}

function liveWorkers(agents: AgentSummary[]) {
  const seen = new Set<string>();
  const workers: { agent: AgentSummary; state: LiveState }[] = [];
  for (const agent of agents) {
    if (agent.stale || agentClassLabel(agent) !== "worker" || !agent.instance_id || seen.has(agent.instance_id)) continue;
    const status = agent.lifecycle_state || agent.runtime_state || agent.state;
    if (["stopped", "stopping", "failed", "crashed", "suspended", "completed", "completed_verified", "dormant", "archived"].includes(status)) continue;
    seen.add(agent.instance_id);
    const signals = [agent.attention_state, agent.runtime_state, agent.state, status];
    let state: LiveState = "unknown";
    if (signals.some(s => s && ["silent", "stuck", "drift", "disconnected", "lost"].includes(s))) state = "unknown";
    else if (signals.some(s => s && ["needs_input", "input_required", "waiting", "blocked", "needs_approval"].includes(s))) state = "waiting";
    else if (["running_task", "running", "working", "busy", "in_progress"].includes(status)) state = "running";
    else if (status === "idle") state = "idle";
    workers.push({ agent, state });
  }
  return workers;
}

export function liveCounts(agents: AgentSummary[]) {
  const result = { running: 0, waiting: 0, idle: 0, unknown: 0 };
  for (const { state } of liveWorkers(agents)) result[state]++;
  return result;
}

// Never attach a past attempt's receipts to the current worker by name alone.
export function currentExecutions(agents: AgentSummary[], usage?: MonitorUsage) {
  const bindings = new Map<string, MonitorAttempt | null>();
  for (const attempt of usage?.active_attempts ?? []) {
    const key = JSON.stringify([attempt.instance_id, attempt.task_id]);
    bindings.set(key, bindings.has(key) ? null : attempt);
  }
  const receipts = new Map<string, UsageRow[]>();
  const keyOf = (id: string, row: MonitorAttempt | UsageRow) =>
    JSON.stringify([id, row.workflow_run_id, row.operation_id, row.attempt_id]);
  if (bindings.size) {
    for (const row of usage?.groups ?? []) {
      if (!row.attempt_id || !row.workflow_run_id || !row.operation_id) continue;
      const key = keyOf(row.role_instance, row);
      const group = receipts.get(key) ?? [];
      group.push(row);
      receipts.set(key, group);
    }
  }
  return liveWorkers(agents).map(({ agent, state }) => {
    const taskId = agent.task_id || agent.active_task;
    const attempt = taskId && (state === "running" || state === "waiting")
      ? bindings.get(JSON.stringify([agent.instance_id, taskId])) ?? undefined : undefined;
    const rows = attempt ? receipts.get(keyOf(agent.instance_id, attempt)) ?? [] : [];
    const tokens = rows.length ? rows.reduce((sum, row) => sum + row.total_tokens, 0) : null;
    return { agent, state, taskId, attempt, rows, tokens };
  });
}

export type Execution = ReturnType<typeof currentExecutions>[number];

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
