import type { Feature, Task } from "../../api/types";
import { taskColumn } from "../kanban/board.js";
import { taskIsEffectivelyTerminal, taskTerminalOutcome } from "../../lib/task-display.js";
import { providers, type RemoteItem } from "./workItemTypes.js";

export const stages = ["triage", "ready", "design", "building", "review", "closed"] as const;
export type Stage = (typeof stages)[number];
type Signal =
  | "classify"
  | "unplanned"
  | "approve"
  | "submitted"
  | "changed"
  | "blocked"
  | "waiting"
  | "assigned"
  | "active"
  | "review"
  | "done"
  | "cancelled"
  | "remoteClosed"
  | "accept"
  | "planning"
  | "unknown";
export type Delivery = { stage: Stage; signal: Signal; actor?: string; reason?: string; attention?: boolean };
export type WorkRow = {
  key: string;
  id: string;
  title: string;
  type: "issue" | "goal" | "candidate" | "project" | "task";
  item?: RemoteItem;
  goal?: Feature;
  children: RemoteItem[];
  tasks: Task[];
  delivery: Delivery;
};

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
  const review = column === "testing" || /^(review|verify|judge|test|qa|validation)(_|$)/i.test(phase);
  const design = /^(spec|design|plan|planning|prd|requirements|architect)(_|$)/i.test(phase);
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
  return { stage, signal: review ? "review" : actor ? "assigned" : "unplanned", actor };
}

// A dispatch receipt alone says nothing about execution or completion.
function tasksDelivery(tasks: Task[]): Delivery | undefined {
  if (!tasks.length) return;
  const states = tasks.map(taskDelivery);
  const unfinished = states.filter((s) => s.stage !== "closed");
  return (
    unfinished.find((s) => s.attention) ??
    unfinished.find((s) => s.signal === "active") ??
    unfinished[0] ??
    states.find((s) => s.signal === "cancelled") ??
    states[0]
  );
}
function issueDelivery(item: RemoteItem, tasks: Task[]): Delivery {
  const current = tasksDelivery(tasks);
  if (item.link.accepted && item.link.accepted !== item.digest) {
    return { stage: "triage", signal: "changed", attention: true };
  }
  if (current) return current;
  if (item.link.run_id) return { stage: "ready", signal: "submitted" };
  if (item.link.task_id) return { stage: "ready", signal: "unknown" };
  if (item.state === "closed") return { stage: "closed", signal: "remoteClosed" };
  if (item.kind === "triage") return { stage: "triage", signal: "classify", attention: true };
  if (item.link.request_id) return { stage: "ready", signal: "approve", attention: true };
  return { stage: "ready", signal: "unplanned", actor: item.assignee };
}
function goalDelivery(goal: Feature, tasks: Task[], children: WorkRow[]): Delivery {
  if (goal.status === "done" || goal.status === "cancelled") {
    return { stage: "closed", signal: goal.status };
  }
  const attention = children.find((c) => c.delivery.attention);
  const current = tasksDelivery(tasks);
  if (attention) return attention.delivery;
  if (current?.stage === "closed")
    return { stage: "review", signal: current.signal === "cancelled" ? "blocked" : "accept", attention: true };
  if (current) return current;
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

export function workModel(items: RemoteItem[], goals: Feature[], tasks: Task[], archive: Task[] = []) {
  const allTasks = uniqueTasks([...archive, ...tasks]);
  const byId = new Map(allTasks.map((t) => [t.id, t]));
  const byRun = indexBy(allTasks, (t) => t.task_card?.execution?.workflow_run_id);
  const byRequest = indexBy(allTasks, (t) => t.task_card?.execution?.request_id);
  const byGoal = indexBy(allTasks, (t) => (typeof t.contract?.feature_id === "string" ? t.contract.feature_id : ""));
  const bySource = indexBy(allTasks, (t) => (typeof t.contract?.source_key === "string" ? t.contract.source_key : ""));
  const byParent = indexBy(items, (i) => (i.parent ? scoped(i, i.parent) : ""));
  const linked = new Set<string>();
  const issues: WorkRow[] = items.map((item) => {
    const link = item.link;
    const explicit = link.task_id && byId.get(link.task_id);
    const run = link.run_id ? (byRun.get(link.run_id) ?? []) : [];
    const request = link.request_id ? (byRequest.get(link.request_id) ?? []) : [];
    const related = uniqueTasks([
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
    return {
      key: "issue:" + item.key,
      id: item.qualified,
      title: item.title,
      type: "issue",
      item,
      children: byParent.get(scoped(item, item.remote_id)) ?? [],
      tasks: related,
      delivery: issueDelivery(item, related),
    };
  });
  const byFeature = indexBy(issues, (row) => row.item?.link.feature_id);
  const features: WorkRow[] = goals.map((goal) => {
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
      children: members.map((row) => row.item!),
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
  const standalone: WorkRow[] = tasks
    .filter(
      (t) =>
        !linked.has(t.id) &&
        !t.contract?.feature_id &&
        !t.contract?.parent_task_id &&
        !t.task_card?.execution?.workflow_run_id &&
        !t.task_card?.execution?.request_id &&
        !t.fanout?.child_id,
    )
    .map((t) => ({
      key: "task:" + t.id,
      id: t.id,
      title: t.title,
      type: "task",
      children: [],
      tasks: [t],
      delivery: taskDelivery(t),
    }));
  return { issues, features, candidates, standalone, allTasks };
}

export const initialFilters = { query: "", source: "", kind: "", owner: "", tag: "", status: "", stage: "", quick: "" };
export type Filters = typeof initialFilters;
export function matchesWork(row: WorkRow, f: Filters) {
  const { stage, attention } = row.delivery;
  if (f.quick === "attention" && !attention) return false;
  if (f.quick === "ready" && !["ready", "triage"].includes(stage)) return false;
  if (f.quick === "active" && !["design", "building"].includes(stage)) return false;
  if (f.quick === "review" && stage !== "review") return false;
  if (f.quick === "closed" && stage !== "closed") return false;
  if (f.stage && stage !== f.stage) return false;
  const query = f.query.trim().toLowerCase();
  const localHit = [row.id, row.title, ...row.tasks.flatMap((t) => [t.id, t.title])]
    .join(" ")
    .toLowerCase()
    .includes(query);
  const items = row.item ? [row.item] : row.children;
  if (f.source === "local" && (row.item || row.type === "project")) return false;
  if (!items.length) {
    return (
      localHit &&
      !f.kind &&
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
      (!f.owner || i.assignee === f.owner) &&
      (localHit ||
        [i.qualified, i.number, i.title, i.url, i.source, i.project?.name, i.link.task_id, i.link.feature_id]
          .join(" ")
          .toLowerCase()
          .includes(query)),
  );
}
