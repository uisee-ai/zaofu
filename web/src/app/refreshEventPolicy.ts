// Control-loop churn events carry no operator-visible state. Keep this one
// denylist shared by global slice invalidation and scoped Delivery refresh.
const REFRESH_NOISE_EVENT_TYPES = new Set([
  "task.requeue.skipped",
  "worker.heartbeat",
  "run.manager.tick.completed",
]);

export function isRefreshNoiseEventType(eventType: string): boolean {
  return REFRESH_NOISE_EVENT_TYPES.has(eventType);
}

export function isTaskBusinessEvent(type: string): boolean {
  if (type === "worker.progress" || type === "phase.progressed") return true;
  return /^(task|feature|dev|test|verify|review|judge|gate|candidate|fanout|workdir|run|ship|workflow|handoff|assignment)\./.test(type)
    && !isRefreshNoiseEventType(type);
}

const REFRESH_EVENT_TYPES = new Set(["stream.gap"]);
const LOCAL_AGENT_STREAM_EVENTS = new Set([
  "agent.session.part.delta",
  "kanban.agent.turn.delta",
  "kanban.agent.message.delta",
  "channel.message.stream.delta",
]);
const REFRESH_EVENT_PREFIXES = [
  "task.",
  "feature.",
  "dev.",
  "review.",
  "verify.",
  "test.",
  "judge.",
  "worker.",
  "kanban.",
  "operator.",
  "candidate.",
  "fanout.",
  "channel.",
  "workflow.invoke.",
  "run.",
  "ship.",
  "runtime.action.",
  "web.action.",
  "skills.",
  "workdir.",
  "reader.",
  "user.",
  "autopilot.",
  "automation.",
  "assignment.",
  "agent.session.",
  "spine_review.",
];

export function shouldRefreshForEvent(eventType: string): boolean {
  if (isRefreshNoiseEventType(eventType)) return false;
  if (LOCAL_AGENT_STREAM_EVENTS.has(eventType)) return false;
  return (
    REFRESH_EVENT_TYPES.has(eventType)
    || REFRESH_EVENT_PREFIXES.some((prefix) => eventType.startsWith(prefix))
  );
}
