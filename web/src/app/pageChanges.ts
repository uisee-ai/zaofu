import { onStreamResume } from "./projectStreamResume.js";
import { isRefreshNoiseEventType } from "./refreshEventPolicy.js";

type Area = "inbox" | "workflow" | "board";
type Listener = (project: string, type: string) => void;
const listeners = new Set<Listener>();

export function notifyPageEvent(project: string, type: string) {
  if (!type || isRefreshNoiseEventType(type)) return;
  for (const receive of listeners) receive(project, type);
}

const reviewEvents = new Set([
  "plan.approval.requested", "plan.approved", "plan.rejected", "approval.resolved",
  "fanout.cancelled", "plan.artifact_package.superseded", "plan.artifact_package.admitted",
  "goal.closure.blocked", "goal.closure.rejected", "goal.closure.superseded", "goal.closure.synthesized",
  "flow.goal.closed", "runtime.attention.needed", "run.delivery.approved", "run.delivery.reviewed",
]);

export function changesReview(type: string) {
  return reviewEvents.has(type);
}

export function changesPage(area: Area, type: string) {
  if (area !== "board" && changesReview(type)) return true;
  if (area === "board") return /^(task|feature|dev|review|verify|test|judge|candidate|fanout|workflow|run|ship)\./.test(type);
  if (area === "workflow") return /^(workflow|run|task|fanout|prd|candidate|ship|delivery)\./.test(type);
  return type === "agent.session.interaction.answered"
    || /^(operator|approval|plan|human|inbox|owner|workflow|prd|delivery|agent\.decision|main_bot\.decision|runtime\.attention)\./.test(type)
    || /^(channel\.(member|consensus|synthesis|question|questions|agent\.reply|history)|kanban\.agent\.plan|main_bot\.prd|run\.(manager\.human_decision|delivery|goal|admission)|goal\.closure|flow\.goal)\./.test(type)
    || /^(channel\.(created|archived)|run\.(started|completed|failed|paused|resumed|cancelled)|schedule\.definition\.changed|task_map\.ready|orchestrator\.semantic\.decision\.admitted)$/.test(type);
}

// The first event starts the timer. Further events never push the deadline
// out. Changes during a read reserve exactly one follow-up, including resume.
export function onPageChange(project: string, area: Area, refresh: () => Promise<unknown>,
  busy: () => boolean = () => false) {
  let closed = false;
  let running = false;
  let pending = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const schedule = () => {
    if (closed) return;
    pending = true;
    if (running || timer !== undefined) return;
    timer = setTimeout(async () => {
      timer = undefined;
      if (closed) return;
      if (busy()) { schedule(); return; }
      running = true;
      pending = false;
      try { await refresh(); }
      finally {
        running = false;
        if (pending) schedule();
      }
    }, area === "board" ? 900 : 400);
  };
  const receive = (scope: string, type: string) => {
    if (scope === project && changesPage(area, type)) schedule();
  };
  listeners.add(receive);
  const unsubscribe = onStreamResume(project, schedule);
  // A failed badge read may have no subsequent event to trigger recovery.
  if (area === "inbox") globalThis.addEventListener?.("online", schedule);
  return () => {
    closed = true;
    clearTimeout(timer);
    listeners.delete(receive);
    unsubscribe();
    if (area === "inbox") globalThis.removeEventListener?.("online", schedule);
  };
}
