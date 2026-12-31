import type { EventRecord, WebChatTurn } from "../src/api/types.js";
import { buildKanbanConversation } from "../src/components/agent-session/projection.js";

function assert(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}
const binding = { project_id: "project", conversation_id: "kanban:project", thread_key: "thread",
  turn_id: "turn", backend: "codex-headless" };
function event(seq: number, type: string, payload: Record<string, unknown>): EventRecord {
  return { id: `evt-${seq}`, seq, ts: `2026-10-27T08:00:0${seq}Z`, type, payload: { ...binding, ...payload } };
}
const events = [
  event(1, "user.message", { target: "kanban-agent", runtime_delivery: "headless", message: "Prepare workflow" }),
  event(2, "kanban.agent.turn.created", { message_event_id: "evt-1" }),
  event(3, "kanban.agent.turn.delta", { control_state: "plan_request_buffering" }),
];
const durable: WebChatTurn = {
  schema_version: "webchat-turn.v1", ...binding, thread_id: "thread", permission_profile: "workspace_writer",
  state: "failed", created_at: "2026-10-27T08:00:00Z", updated_at: "2026-10-27T08:01:00Z",
};
function project(turn = durable, history = events) {
  return buildKanbanConversation({ events: history, activeThreadId: "thread", projectId: "project",
    conversationId: "kanban:project", backend: binding.backend, durableTurns: [turn] }).threads[0];
}
const failed = project();
assert(failed.turns.flatMap(turn => turn.runs).some(run => run.status === "failed"), "missing terminal event must settle failed run");
assert(!failed.turns.some(turn => turn.cards.some(card => card.payload?.preparing)), "terminal state removes stale Preparing");
assert(!failed.turns.some(turn => turn.runs.some(run => run.parts.some(part => part.state === "streaming"))), "parts must stop streaming");
assert(project({ ...durable, thread_id: "elsewhere" }).turns.some(turn => turn.runs.some(run => run.status === "streaming")),
  "different thread must not settle this run");
assert(project({ ...durable, updated_at: "2026-10-27T08:00:01Z" }).turns.some(turn => turn.runs.some(run => run.status === "streaming")),
  "newer resumed stream must survive stale runtime poll");
const question = { request_id: "question", request_event_id: "evt-4", revision: 1, question_id: "question",
  header: "Confirm", question: "Where?", options: [{ id: "existing", label: "Existing repo", submit_mode: "continue" },
    { id: "new", label: "New repo", submit_mode: "continue" }],
  allow_other: true, valid: true, turn_id: "turn", backend: binding.backend };
const withQuestion = [...events, event(4, "kanban.agent.plan.requested", { plan_request: question })];
const paused = project({ ...durable, state: "waiting_input" }, withQuestion);
assert(paused.turns.some(turn => turn.cards.some(card => card.planRequest && card.status === "waiting_input")),
  "paused question must remain answerable");
const cancelled = project({ ...durable, state: "cancelled" }, withQuestion);
assert(cancelled.turns.some(turn => turn.cards.some(card => card.planRequest && card.status === "cancelled")),
  "cancelled question must become a noninteractive receipt");
// The history reader and webchat runtime can describe the same reply using different ids.
const answer = "P0-143 检查会话与模型。";
const complete = { ...durable, state: "completed", current_attempt_id: "a" };
const history = [...events.slice(0, 2), event(4, "kanban.agent.reply", { answer })];
const rows = [
  { part_id: "0", kind: "status", preview: "running", seq: 0 },
  { part_id: "1", kind: "text", preview: "P", seq: 1 },
  { part_id: "2", kind: "text", preview: "0-143 检查", seq: 2 },
  { part_id: "3", kind: "text", preview: "会话与模型。", seq: 3 },
  { part_id: "4", kind: "usage", seq: 4 },
  { part_id: "5", kind: "final_text", preview: answer, seq: 5, refs: { message_id: "reply" } },
];
function replay(historyRows = history, parts: Record<string, unknown>[] = rows, turn: WebChatTurn = complete) {
  return buildKanbanConversation({ events: historyRows, activeThreadId: "thread",
    durableTurns: [turn], durableTurnParts: { turn: parts } })
    .threads[0].turns.flatMap(t => t.runs).flatMap(r => r.parts);
}
const restored = replay();
const replies = restored.filter(part => part.kind === "text");
assert(replies.length === 1 && replies[0].content === answer && replies[0].sourceEvent?.id === "evt-4",
  "a completed reply must not repeat as runtime preview fragments");
assert(!restored.some(p => p.kind === "tool"), "usage and final text are not tool activity");
assert(restored.filter(p => p.kind === "status").length === 1, "skip duplicate running metadata");
assert(replay(history, [{ part_id: "short", kind: "final_text", preview: "P0" }])
  .find(p => p.kind === "text")?.content === answer, "a shortened preview cannot replace a complete reply");
const partial = [...events.slice(0, 2), event(3, "kanban.agent.turn.delta", { message_type: "text", content: "P" })];
const repaired = replay(partial).filter(p => p.kind === "text");
assert(repaired.length === 1 && repaired[0].content === answer,
  "a committed final part restores a missing reply over an incomplete live stream");
const fragments = replay(events.slice(0, 2), rows.slice(0, 4)).filter(p => p.kind === "text");
assert(fragments.length === 1 && fragments[0].content === answer && fragments[0].title === "Response",
  "without a final record, combine the persisted deltas in the same attempt");
const inProgress = replay(partial, rows.slice(0, 2), { ...complete, state: "running" }).filter(p => p.kind === "text");
assert(inProgress.length === 1 && inProgress[0].content === "P", "do not repeat live text during polling");
const activities = replay(history, [...rows,
  { part_id: "6", kind: "tool_call", refs: { tool_name: "read" }, seq: 6 },
  { part_id: "7", kind: "thinking", preview: "Checking", seq: 7 },
  { part_id: "8", kind: "text", preview: "Independent review", refs: { member_id: "reviewer" }, seq: 8 },
]);
assert(activities.some(p => p.toolName === "read") && activities.some(p => p.kind === "thinking"),
  "preserve real tools and thinking traces");
assert(activities.some(p => p.content === "Independent review"), "preserve another member's contribution");
assert(!replay(events.slice(0, 2), rows, { ...complete, thread_id: "another" }).some(p => p.kind === "text"),
  "do not attach parts from another thread");
assert(!replay(events.slice(0, 2), rows.map(r => ({ ...r, attempt_id: "previous" }))).some(p => p.kind === "text"),
  "do not surface a previous attempt as the current answer");

console.log("durable run projection tests passed");
