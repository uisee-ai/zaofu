import type { Feature, Task } from "../../api/types";
import { matchingWorkflow } from "../kanban/taskWorkflow.js";
import { taskColumn } from "../kanban/board.js";
import { taskIsEffectivelyTerminal, taskTerminalOutcome } from "../../lib/task-display.js";
import { providers, type RemoteItem } from "./workItemTypes.js";

export const stages = ["triage", "ready", "design", "building", "review", "closed"] as const;
export type Stage = (typeof stages)[number];
type Signal =
  | "workflow"
  | "classify"
  | "unplanned"
  | "approve"
  | "submitted"
  | "starting"
  | "startFailed"
  | "changed"
  | "blocked"
  | "waiting"
  | "assigned"
  | "active"
  | "review"
  | "done"
  | "cancelled"
  | "remoteClosed"
  | "verifiedOpen"
  | "accept"
  | "planning"
  | "unknown";
export type Delivery = { stage: Stage; signal: Signal; workflow?: ReturnType<typeof matchingWorkflow>; actor?: string; reason?: string; attention?: boolean };
export type WorkRow = {
  key: string;
  id: string;
  title: string;
  type: "issue" | "goal" | "candidate" | "project" | "task";
  item?: RemoteItem;
  localKind?: "feat" | "issue";
  parentId?: string;
  goal?: Feature;
  children: RemoteItem[];
  directTasks?: Task[];
  partial?: boolean;
  requestId?: string;
  runId?: string;
  tasks: Task[];
  delivery: Delivery;
};

/** A local workflow may retain its contract after its feature leaves the board. */
export function deliveryFeatureId(row?: WorkRow) {
  if (!row) return undefined;
  if (row.goal) return row.goal.id;
  if (row.localKind === "issue" && row.parentId) return row.parentId;
  if (row.item?.link.feature_id) return row.item.link.feature_id;
  if (row.type !== "task") return undefined;
  const feature = row.tasks.find(task => task.id === row.id)?.contract?.feature_id;
  return typeof feature === "string" ? feature.trim() || undefined : undefined;
}

export function successful(task: Task) {
  return taskIsEffectivelyTerminal(task) && taskTerminalOutcome(task) === "success";
}

export function taskDelivery(task: Task): Delivery {
  if (taskIsEffectivelyTerminal(task)) {
    return { stage: "closed", signal: successful(task) ? "done" : "cancelled" };
  }
  const column = taskColumn(task);
  const exec = task.task_card?.execution;
  const attention = task.task_card?.attention ?? task.attention;
  const worker = exec?.active_instances?.[0];
  const actor = worker?.instance_id || task.task_card?.owner.actor_id || task.assigned_to;
  const phase = exec?.stage || task.workflow_phase || task.task_card?.current_stage || task.phase || "";
  const waiting = exec?.waiting_for;
  const review =
    column === "testing" ||
    /^(review|verify|judge|test|qa|validation)(_|$)/i.test(phase) ||
    /-(lanes-(verify|final)|post-verify-discovery|judge-advisory)$/.test(phase);
  const design =
    /^(spec|design|plan|planning|prd|requirements|architect)(_|$)/i.test(phase) ||
    phase === "prd-scan" ||
    phase === "prd-plan";
  const stage = review ? "review" : design ? "design" : column === "ready" ? "ready" : "building";
  if (
    attention?.required ||
    column === "blocked" ||
    ["failed", "blocked", "suspended"].includes(exec?.state || task.status)
  ) {
    return {
      stage,
      signal: "blocked",
      actor,
      attention: true,
      reason: attention?.label || waiting || task.blocked_reason,
    };
  }
  if (waiting) return { stage, signal: "waiting", actor, reason: waiting };
  if (worker || exec?.state === "running" || task.status === "in_progress") return { stage, signal: "active", actor };
  if (!review && !actor) return { stage: "ready", signal: "unplanned" };
  return { stage, signal: review ? "review" : "assigned", actor };
}

// A dispatch receipt alone says nothing about execution or completion.
function tasksDelivery(tasks: Task[]): Delivery | undefined {
  if (!tasks.length) return;
  const states = tasks.map(taskDelivery);
  const unfinished = states.filter((s) => s.stage !== "closed");
  return (
    unfinished.find((s) => s.attention) ??
    unfinished.find((s) => s.signal === "active" && s.stage !== "review") ??
    unfinished.find((s) => s.signal === "active") ??
    unfinished[0] ??
    states.find((s) => s.signal === "cancelled") ??
    states[0]
  );
}
function issueDelivery(item: RemoteItem, tasks: Task[], run: Task[]): Delivery {
  const current = tasksDelivery(tasks);
  if (
    item.link.accepted &&
    item.link.accepted !== item.digest &&
    !item.link.closure_confirmed &&
    !item.link.delivery_reviewed
  ) {
    return { stage: "triage", signal: "changed", attention: true };
  }
  if (item.link.scope_conflict) return { stage: "review", signal: "blocked", attention: true };
  if (item.link.run_id && current?.stage === "closed" && item.state !== "closed") {
    if (current.signal === "cancelled") return { stage: "review", signal: "blocked", attention: true };
    const verified = item.link.task_ids?.length === tasks.length && item.link.verified_count === tasks.length;
    return { stage: "review", signal: verified ? "verifiedOpen" : "review", attention: true };
  }
  if (current) return current;
  if (item.link.run_id) {
    // A PRD anchor can report active planning before any deliverable task exists.
    if (item.link.task_ids?.length === 0) {
      for (const task of run) {
        const exec = task.task_card?.execution;
        if (exec?.state !== "running" || (exec.request_id && exec.request_id !== item.link.request_id)) continue;
        const phase = taskDelivery(task);
        if (phase.stage === "design") return phase;
      }
    }
    const start = item.link.runtime_start;
    if (start?.status === "failed")
      return { stage: "ready", signal: "startFailed", reason: start.failure_class || start.reason, attention: true };
    if (start?.status === "starting") return { stage: "ready", signal: "starting" };
    return { stage: "ready", signal: "submitted" };
  }
  if (item.link.task_id) return { stage: "ready", signal: "unknown" };
  if (item.state === "closed") return { stage: "closed", signal: "remoteClosed" };
  if (item.kind === "triage")
    return { stage: "triage", signal: "classify", attention: true, actor: item.link.agent_id };
  if (item.link.request_id) return { stage: "ready", signal: "approve", attention: true };
  if (item.link.agent_id) return { stage: "ready", signal: "assigned", actor: item.link.agent_id };
  return { stage: "ready", signal: "unplanned", actor: item.assignee };
}
function goalDelivery(goal: Feature, tasks: Task[], children: WorkRow[]): Delivery {
  if (goal.status === "done" || goal.status === "cancelled") {
    return { stage: "closed", signal: goal.status };
  }
  const attention = children.find((c) => c.delivery.attention);
  const current = tasksDelivery(tasks);
  if (attention) {
    // Pending external closure on a sibling should not hide work still being implemented.
    if (["review", "verifiedOpen"].includes(attention.delivery.signal) && current && current.stage !== "closed") {
      return { ...current, attention: true };
    }
    return attention.delivery;
  }
  if (current?.stage === "closed")
    return { stage: "review", signal: current.signal === "cancelled" ? "blocked" : "accept", attention: true };
  if (current) return current;
  const planning = children.find((c) => c.delivery.stage === "design");
  if (planning) return planning.delivery;
  if (children.some((c) => c.delivery.signal === "starting")) return { stage: "ready", signal: "starting" };
  if (children.some((c) => c.delivery.signal === "submitted")) return { stage: "ready", signal: "submitted" };
  return goal.status === "planning" ? { stage: "design", signal: "planning" } : { stage: "ready", signal: "unknown" };
}

function indexBy<T>(rows: T[], key: (row: T) => string | undefined) {
  const map = new Map<string, T[]>();
  for (const row of rows) {
    const id = key(row);
    if (!id) continue;
    const list = map.get(id);
    if (list) list.push(row);
    else map.set(id, [row]);
  }
  return map;
}
const uniqueTasks = (tasks: Task[]) => [...new Map(tasks.map((task) => [task.id, task])).values()];
const scoped = (item: RemoteItem, id: string) => JSON.stringify([item.provider, item.binding, id]);

export function workModel(items: RemoteItem[], goals: Feature[], tasks: Task[], archive: Task[] = [],
  requests: Record<string, unknown>[] = []) {
  const allTasks = uniqueTasks([...archive, ...tasks]);
  const byId = new Map(allTasks.map((t) => [t.id, t]));
  const byRun = indexBy(allTasks, (t) => t.task_card?.execution?.workflow_run_id);
  const byRequest = indexBy(allTasks, (t) => t.task_card?.execution?.request_id);
  const byGoal = indexBy(allTasks, (t) => (typeof t.contract?.feature_id === "string" ? t.contract.feature_id : ""));
  const bySource = indexBy(allTasks, (t) => (typeof t.contract?.source_key === "string" ? t.contract.source_key : ""));
  const byParent = indexBy(items, (i) => (i.parent ? scoped(i, i.parent) : ""));
  const remote = new Map(items.map((item) => [scoped(item, item.remote_id), item]));
  const linked = new Set<string>();
  const direct = new Map<string, Task[]>();
  for (const item of items) {
    const link = item.link;
    const explicit = link.task_id && byId.get(link.task_id);
    const run = link.run_id ? (byRun.get(link.run_id) ?? []) : [];
    const request = link.request_id ? (byRequest.get(link.request_id) ?? []) : [];
    const related = link.task_ids
      ? link.task_ids.flatMap((id) => byId.get(id) ?? [])
      : uniqueTasks([
          ...(explicit ? [explicit] : []),
          ...(bySource.get(item.key) ?? []).filter((t) => {
            const execution = t.task_card?.execution;
            return (
              (!link.run_id || !execution?.workflow_run_id || link.run_id === execution.workflow_run_id) &&
              (!link.request_id || !execution?.request_id || link.request_id === execution.request_id)
            );
          }),
          ...run.filter(
            (t) =>
              !t.task_card?.execution?.request_id ||
              !link.request_id ||
              t.task_card.execution.request_id === link.request_id,
          ),
          ...request.filter(
            (t) =>
              !t.task_card?.execution?.workflow_run_id ||
              !link.run_id ||
              t.task_card.execution.workflow_run_id === link.run_id,
          ),
        ]);
    for (const task of related) linked.add(task.id);
    direct.set(item.key, related);
  }
  const issues: WorkRow[] = items.map((item) => {
    // The subtree is a progress view. Never use it to authorize a write on the parent.
    const seen = new Set([item.key]);
    const children: RemoteItem[] = [];
    let partial = !!item.partial;
    const missingTasks = (i: RemoteItem) => (i.link.task_ids?.length ?? 0) > (direct.get(i.key)?.length ?? 0);
    partial ||= missingTasks(item);
    const queue = [item];
    for (const parent of queue) {
      const next = new Map((byParent.get(scoped(parent, parent.remote_id)) ?? []).map((c) => [c.key, c]));
      for (const id of parent.children ?? []) {
        const child = remote.get(scoped(parent, id));
        if (child && (!child.parent || child.parent === parent.remote_id)) next.set(child.key, child);
        else partial = true;
      }
      for (const child of next.values()) {
        if (seen.has(child.key)) {
          partial = true;
          continue;
        }
        partial ||= !!child.partial || missingTasks(child);
        seen.add(child.key);
        children.push(child);
        queue.push(child);
      }
    }
    const tasks = uniqueTasks(queue.flatMap((member) => direct.get(member.key) ?? []));
    return {
      key: "issue:" + item.key,
      id: item.qualified,
      title: item.title,
      type: "issue",
      item,
      children,
      partial,
      directTasks: direct.get(item.key),
      tasks,
      delivery: issueDelivery(item, direct.get(item.key) ?? [], byRun.get(item.link.run_id ?? "") ?? []),
    };
  });
  const byFeature = indexBy(issues, (row) => row.item?.link.feature_id);
  // Runtime references are navigable on the delivery page, but do not create product features.
  const visibleGoals = goals.filter((goal) => !goal.source?.startsWith("fallback:") || byFeature.has(goal.id));
  const features: WorkRow[] = visibleGoals.map((goal) => {
    const members = byFeature.get(goal.id) ?? [];
    const related = uniqueTasks([...members.flatMap((row) => row.tasks), ...(byGoal.get(goal.id) ?? [])]);
    for (const task of related) linked.add(task.id);
    return {
      key: "goal:" + goal.id,
      id: goal.id,
      title: goal.title,
      type: "goal",
      goal,
      tasks: related,
      children: [...new Map(members.flatMap((row) => [row.item!, ...row.children]).map((i) => [i.key, i])).values()],
      partial: members.some((row) => row.partial),
      delivery: goalDelivery(goal, related, members),
    };
  });
  const candidates: WorkRow[] = issues
    .filter(({ item }) => item && !item.link.feature_id && ["feat", "group"].includes(item.kind))
    .map((row) => ({ ...row, type: "candidate" }));
  const projects = indexBy(issues, ({ item }) =>
    item?.project?.id && item.project.name ? scoped(item, item.project.id) : "",
  );
  for (const [key, members] of projects) {
    const first = members[0].item!;
    const related = uniqueTasks(members.flatMap((row) => row.tasks));
    candidates.push({
      key: "project:" + key,
      id: providers[first.provider] + " · " + first.source,
      title: first.project!.name,
      type: "project",
      children: members.map((row) => row.item!),
      tasks: related,
      delivery: members.find((row) => row.delivery.attention)?.delivery ??
        tasksDelivery(related) ?? { stage: "ready", signal: "unplanned" },
    });
  }
  // The project request list is newest first. Never override a pinned board binding.
  const byTask = indexBy(requests, (r) => typeof r.task_id === "string" ? r.task_id : "");
  const standalone: WorkRow[] = [];
  const workflows: WorkRow[] = [];
  const active = new Set(tasks.map(t => t.id));
  for (const task of allTasks) {
    const kind = task.work_item_kind ?? task.contract?.work_item_kind;
    const localKind = kind === "feat" || kind === "issue" ? kind : undefined;
    const parent = task.parent_task_id || task.contract?.parent_task_id;
    if (linked.has(task.id) || (parent && localKind !== "issue") || (!localKind && task.fanout?.child_id)) continue;
    const execution = task.task_card?.execution;
    let runId = execution?.workflow_run_id;
    let requestId = execution?.request_id;
    let delivery = taskDelivery(task);
    if ((runId || requestId) && !parent && active.has(task.id)
      && task.status === "backlog" && ["assigned", "unplanned"].includes(delivery.signal)) {
      const workflow = matchingWorkflow(task, byTask.get(task.id));
      runId = workflow?.runId || runId;
      requestId = workflow?.requestId || requestId;
      const status = workflow?.status;
      const review = status === "completed" || status === "done";
      const attention = review || status === "failed" || status === "blocked" || status === "waiting_human";
      const started = ["running", "recovering", "paused", "blocked", "failed", "waiting_human", "waiting"].includes(status || "");
      delivery = { stage: started ? "building" : review ? "review" : "ready", signal: "workflow", workflow, attention };
    }
    if (!runId && !requestId && active.has(task.id) && delivery.stage !== "closed") {
      const pending = byTask.get(task.id)?.[0];
      const status = String(pending?.status);
      if (typeof pending?.request_id === "string" && !pending.run_id &&
          ["proposed", "synthesis_queued", "synthesis_running", "clarifying", "preparation_failed", "preparation_blocked"].includes(status)) {
        requestId = pending.request_id;
        if (status === "proposed") delivery = { stage: "design", signal: "approve", attention: true };
        else if (status.startsWith("synthesis_")) delivery = { stage: "design", signal: "planning" };
        else delivery = { stage: "design", signal: "blocked", attention: true };
      }
    }
    const row: WorkRow = { key: "task:" + task.id, id: task.id, title: task.title, type: "task",
      children: [], tasks: [task], delivery, runId, requestId };
    if (localKind) {
      row.localKind = localKind;
      if (typeof parent === "string" && parent) row.parentId = parent;
      (localKind === "feat" ? features : issues).push(row);
    }
    if (runId || requestId) workflows.push(row);
    else if (!localKind && active.has(task.id) && !task.contract?.feature_id) standalone.push(row);
  }
  const localChildren = indexBy(issues, (row) => row.localKind === "issue" ? row.parentId : "");
  for (const row of features) {
    if (row.localKind !== "feat") continue;
    row.tasks.push(...(localChildren.get(row.id) ?? []).flatMap(child => child.tasks));
  }
  return { issues, features, candidates, standalone, workflows, allTasks };
}

export const initialFilters = { query: "", source: "", kind: "", owner: "", tag: "", status: "", stage: "", quick: "" };
export type Filters = typeof initialFilters;
export function matchesWork(row: WorkRow, f: Filters) {
  const { stage, attention, signal, workflow } = row.delivery;
  if (f.quick === "attention" && !attention) return false;
  // A paused run retains its stage. Unknown activity cannot establish either quick filter.
  if (signal === "workflow") {
    if (f.quick === "ready" && !["queued", "requested", "submitted", "approved", "ready"].includes(workflow?.status || "")) return false;
    if (f.quick === "active" && !["running", "recovering"].includes(workflow?.status || "")) return false;
  } else {
    if (f.quick === "ready" && !["ready", "triage"].includes(stage)) return false;
    if (f.quick === "active" && !["design", "building"].includes(stage)) return false;
  }
  if (f.quick === "review" && stage !== "review") return false;
  if (f.quick === "closed" && stage !== "closed") return false;
  if (f.stage && stage !== f.stage) return false;
  const query = f.query.trim().toLowerCase();
  const localHit = [row.id, row.title, row.parentId, row.runId, row.requestId,
    ...row.tasks.flatMap((t) => [t.id, t.title])]
    .join(" ")
    .toLowerCase()
    .includes(query);
  const items = row.item ? [row.item] : row.children;
  if (f.source === "local" && (row.item || row.type === "project")) return false;
  if (!items.length) {
    return (
      localHit &&
      (!f.kind || f.kind === row.localKind) &&
      !f.tag &&
      (!f.source || f.source === "local") &&
      (!f.status || (f.status === "closed") === (stage === "closed")) &&
      (!f.owner || row.tasks.some((t) => t.assigned_to === f.owner))
    );
  }
  // Require all source predicates on one member. Retain the full group for progress.
  return items.some(
    (i) =>
      (!f.source || f.source === "local" || i.binding === f.source) &&
      (!f.kind || i.kind === f.kind) &&
      (!f.tag || i.labels.includes(f.tag)) &&
      (!f.status || f.status === i.state) &&
      (!f.owner || i.assignee === f.owner || i.link.agent_id === f.owner) &&
      (localHit ||
        [
          i.qualified,
          i.number,
          i.title,
          i.url,
          i.source,
          i.project?.name,
          i.link.agent_id,
          i.link.task_id,
          i.link.feature_id,
        ]
          .join(" ")
          .toLowerCase()
          .includes(query)),
  );
}

// Resolve links only against the current operator's visible integration records.
export function taskOrigins(items: RemoteItem[], task: Task) {
  const execution = task.task_card?.execution;
  return items.filter(({ key, link }) => {
    if (link.history?.some((h) => h.task_ids?.includes(task.id) || h.task_id === task.id)) return true;
    if (link.task_ids) return link.task_ids.includes(task.id);
    if (link.task_id === task.id) return true;
    if (link.run_id && execution?.workflow_run_id && execution.workflow_run_id !== link.run_id) return false;
    if (link.request_id && execution?.request_id && execution.request_id !== link.request_id) return false;
    return (
      task.contract?.source_key === key ||
      (link.run_id && link.run_id === execution?.workflow_run_id) ||
      (link.request_id && link.request_id === execution?.request_id)
    );
  });
}
