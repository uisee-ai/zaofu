import type { WebChatRuntime } from "../src/api/types";
import { replyFilePath } from "../src/components/main-bot/replyFilePath.js";
import { activityGroups, commandProgram, displayCommand, responseStatus, runningActions, showResponseActivity } from "../src/components/main-bot/responseStatus.js";
import { applyLiveStreamEvent, buildRenderedTurns } from "../src/components/main-bot/turnProjection.js";

function assert(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

const start = "2026-12-13T12:01:50Z";
const end = "2026-12-13T12:03:02Z";
const time = { startedAt: start, endedAt: end };
const run = responseStatus({ ...time, state: "running" }, Date.parse(start) + 12000);
assert(run.label === "Working for" && run.elapsed === "12s", "count from execution, excluding queue time");
const completed = responseStatus({ ...time, state: "completed" }, Date.parse(end) + 90000);
assert(completed.elapsed === "1m 12s", "a settled turn never restarts its timer");
for (const [state, label] of Object.entries({
  queued: "Queued", submitted: "Submitted", claimed: "Preparing", retry_wait: "Waiting to retry",
  resume_queued: "Waiting to resume", waiting_input: "Waiting for your input",
})) {
  const status = responseStatus({ ...time, state });
  assert(status.label === label && !status.elapsed, "waiting never simulates execution: " + state);
}
for (const state of ["failed", "cancelled", "interrupted", "abandoned"]) {
  const status = responseStatus({ ...time, state });
  assert(status.tone === (state === "failed" ? "failed" : "stopped") && status.elapsed === "1m 12s",
    "failure and interruption are separate from completion: " + state);
}
assert(!responseStatus({state: "running"}).elapsed, "a missing start cannot supply elapsed time");
assert(!responseStatus({state: "completed", startedAt: start}).elapsed, "do not run a live clock for old replies");
assert(!responseStatus({state: "completed", startedAt: end, endedAt: start}).elapsed, "reject negative times");

assert(responseStatus({state: "completed"}).label === "Worked", "unknown duration still labels genuine work");
assert(responseStatus({state: "running"}).label === "Working...", "no made-up live start time");
assert(responseStatus({state: "streaming", startedAt: start}, Date.parse(start) + 59999).elapsed === "59s",
  "live timers show elapsed whole seconds");
for (const [duration, expected] of [
  [0, "1ms"], [900, "900ms"], [1249, "1.2s"], [9950, "10s"], [10499, "10s"],
  [59500, "1m 0s"], [3599500, "1h"], [3603000, "1h 3s"], [3720000, "1h 2m 0s"],
] as const) {
  const endedAt = new Date(Date.parse(start) + duration).toISOString();
  const status = responseStatus({state: "completed", startedAt: start, endedAt});
  assert(status.label === "Worked for" && status.elapsed === expected, "duration boundary " + duration);
}
const command = "/bin/zsh -lc \"rg -n 'run' src\ncat file\"";
assert(displayCommand(command) === "rg -n 'run' src\ncat file" && commandProgram(command) === "rg",
  "live summary shows the program, nested details preserve the command");
assert(displayCommand("npm test") === "npm test" && commandProgram("/usr/bin/git status") === "git",
  "leave unwrapped command text alone");
assert(commandProgram("/bin/zsh -lc 'pwd'") === "pwd", "single word wrapper");
assert(commandProgram('/bin/zsh -lc "node <<EOF\\nlong command') === "node", "a truncated wrapper names its program");
assert(!commandProgram("KEY=value npm test"), "do not present an assignment as the program");

const row = { turn_id: "t1", state: "running", started_at: start, created_at: start };
const user = { role: "user", message_id: "m1", content: "Investigate", created_at: start, refs: { turn_id: "t1" } };
const firstReply = { role: "assistant", message_id: "m2", created_at: end, content: "Reply", attachment_refs: [{ turn_id: "t1" }] };
const history = {
  thread_id: "cart", turns: [row],
  messages: [{ role: "assistant", message_id: "old", content: "Older unbound answer" }, user],
};
const project = (data: unknown) => buildRenderedTurns(data as WebChatRuntime, [], [], []);
const pending = project(history);
assert(pending[0].turnId === undefined && pending.at(-1)?.startedAt === start, "an unbound reply cannot borrow another turn's work");
const paused = { ...history, turns: [{...row, state: "waiting_input"}],
  interactions: [{turn_id: "t1", status: "pending", kind: "tool_approval"}] };
const event = { type: "kanban.agent.turn.delta", payload: { thread_id: "cart", turn_id: "t1", kind: "tool", tool_call_id: "c", command: "npm test" } };
const live = applyLiveStreamEvent(null, event, "cart");
assert(replyFilePath("/work/site/index.html", "/work/site") === "index.html", "absolute checkout link");
assert(replyFilePath("./game%20one.htm", "/work/site") === "game one.htm", "relative checkout link");
for (const path of ["%2e%2e/secret", "/work/site2/index.html", "//example.com/i.htm", "file:/i.htm",
  "dir/../secret", "/work/site/.git/config", "a%00b", "bad%", "https://host/game.html"]) {
  assert(!replyFilePath(path, "/work/site"), "reject outside or malformed: " + path);
}
const native = applyLiveStreamEvent(null, { ...event, payload: {
  ...event.payload, command: "", tool: "exec_command", message_type: "tool_use", input: { cmd: "npm test" },
} }, "cart");
assert(native?.parts[0].command === "npm test", "nested live command");
const replay = {...history, turn_parts: { t1: [
  {kind: "status", preview: "Working...", refs: {}},
  {kind: "reasoning", preview: "not public"},
  {kind: "status", preview: "Checking", refs: { commentary_id: "note" }},
  {kind: "status", preview: " files", refs: { commentary_id: "note" }},
  {kind: "tool_use", refs: {tool_name: "exec_command", tool_call_id: "c", command: "npm test"}},
  {kind: "tool_result", preview: "Assertion failed", state: "committed", refs: {tool_call_id: "c", tool_outcome: "failed"}},
  {kind: "tool_use", refs: {tool_name: "exec_command", tool_call_id: "next", command: "npm test"}},
] }};
const projected = buildRenderedTurns(replay as unknown as WebChatRuntime, [], [], [], native).at(-1)!;
assert(projected.parts.length === 3 && projected.parts[0].content === "Checking files", "only public progress survives");
assert(projected.parts[1].status === "failed" && projected.parts[1].content === "Assertion failed", "failure survives replay");
assert(activityGroups(projected.parts)[1].length === 2, "distinct invocations grouped, duplicate folded");
assert(JSON.stringify(projected.parts) === JSON.stringify(project(replay).at(-1)?.parts), "stable after refresh");
assert(runningActions(projected).length === 1 && runningActions(projected)[0].payload?.tool_call_id === "next",
  "only the outstanding tool is running");
for (const state of ["cancelled", "completed", "waiting_input", "failed"]) {
  assert(!runningActions({...projected, state}).length, "no live action after " + state);
}
assert(!runningActions({...projected, content:"Answer"}).length, "no spinner over the answer");
assert(!runningActions({...projected, parts: projected.parts.slice(0, 2)}).length, "show thinking again after result");
const closed = project({...history, turn_parts:{t1:[
  {kind:"tool_use", state:"committed", refs:{tool_call_id:"empty", command:"pwd"}},
  {kind:"tool_result", state:"committed", refs:{tool_call_id:"empty", tool_outcome:"completed"}},
]}}).at(-1)!;
assert(closed.parts.length === 1 && closed.parts[0].status === "completed" && !runningActions(closed).length,
  "an empty result closes a command without adding another step");
const statusEvent = { ...event, payload: { thread_id:"cart", turn_id:"t1", message_type:"status",
  commentary_id:"note", content:"Checking" } };
const silent = applyLiveStreamEvent(null, {...statusEvent, payload:{ ...statusEvent.payload, commentary_id:"" }}, "cart");
assert(!silent, "never display unmarked status");
const initial = applyLiveStreamEvent(null, statusEvent, "cart");
const continued = applyLiveStreamEvent(initial, {...statusEvent, payload:{ ...statusEvent.payload, content:" files" }}, "cart");
assert(initial?.parts[0].content === "Checking", "do not mutate the previous state");
const partial = {...history, turn_parts:{ t1:replay.turn_parts.t1.slice(0, 3) }};
const racing = buildRenderedTurns(partial as unknown as WebChatRuntime, [], [], [], continued).at(-1)!;
assert(racing.parts.length === 1 && racing.parts[0].content === "Checking files", "merge overlapping note prefixes");
const restored = buildRenderedTurns(replay as unknown as WebChatRuntime, [], [], [], initial).at(-1)!;
assert(restored.parts.length === 3 && restored.parts[0].content === "Checking files", "older delta cannot rewind the note");
const grouped = activityGroups([
  { kind: "tool", tool_name: "js" }, { kind: "tool", tool_name: "js" }, { kind: "status", content: "Next" },
  { kind: "tool", tool_name: "js" }, { kind: "tool", command:"ls" },
]);
assert(grouped.map(g => g.length).join() === "2,1,1,1", "notes separate even identical tools");
const withDirective = project({...history, turn_parts:{t1:[
  {kind:"status", preview:"::browser-", refs:{commentary_id:"control"}},
  {kind:"status", preview:'complete{title="Finished preview"}', refs:{commentary_id:"control"}},
  {kind:"status", preview:"Example: ::browser-complete is a marker", refs:{commentary_id:"quote"}},
]}}).at(-1)!;
assert(withDirective.parts.length === 1 && withDirective.parts[0].content?.startsWith("Example"),
  "filter the browser control marker after assembling chunks, while keeping ordinary prose");
const ask = project({...history, interactions:[{turn_id:"t1", status:"pending", kind:"ask_user"}]}).at(-1)!;
assert(responseStatus(ask).label === "Waiting for your input", "pending input takes priority over a running snapshot");
const waiting = buildRenderedTurns(paused as unknown as WebChatRuntime, [], [], [], live).at(-1)!;
assert(responseStatus(waiting).label === "Waiting for your approval", "late output cannot reopen a waiting turn");
const result = applyLiveStreamEvent(live, { ...event, payload: { ...event.payload, kind: "tool_result", command: "", status: "failed" } }, "cart");
assert(result?.parts[0].command === "npm test" && result.parts[0].status === "failed", "a tool result preserves the command and real failure");
const done = project({ ...history, turns: [{ ...row, state: "completed", ended_at: end }],
  messages: [user, firstReply, {role: "assistant", message_id: "m3", created_at: end, content: "Done"}],
  turn_parts: {t1: [{kind: "final_text", refs: {message_id: "m3"}}]},
});
const owners = done.filter(turn => turn.role === "assistant" && turn.turnId === "t1");
assert(owners.length === 1 && owners[0].messageId === "m3" && owners[0].endedAt === end,
  "only the latest bound reply after a resume owns the activity and diff");
const stopped = project({ ...history, turns: [{ ...row, state: "cancelled", ended_at: end }] });
assert(stopped.at(-1)?.state === "cancelled", "an interrupted turn stays visible even without output");
assert(!stopped.at(-1)?.stoppedByUser, "cancellation alone does not imply user intent");
for (const reason of ["operator_cancel", "operator_force_stop"]) {
  const cancelled = { ...row, state: "cancelled", ended_at: end, terminal_reason: reason };
  for (const messages of [[user], [user, firstReply]]) {
    const turn = project({ ...history, turns: [cancelled], messages }).at(-1)!;
    assert(turn.stoppedByUser && responseStatus(turn).label === "You stopped after", "explicit stop survives refresh");
    assert(responseStatus({ ...turn, endedAt: undefined }).label === "You stopped this response", "untimed stop");
  }
}

const restoredHistory = {
  messages: [user, firstReply],
  context_dividers: [
    { id: "brief", kind: "compact", created_at: "2026-12-13T12:02:00Z", summary: "First summary" },
    { id: "reset", kind: "clear", created_at: "2026-12-13T12:04:00Z", summary: "" },
  ],
};
for (const restored of [project(restoredHistory), project(JSON.parse(JSON.stringify(restoredHistory)))]) {
  assert(restored.map(t => t.dividerKind ?? t.role).join() === "user,compact,assistant,clear",
    "context markers survive a fresh runtime snapshot in timeline order, exactly once");
  assert(restored[1].content === "First summary" && restored[1].id === "brief" && !restored[3].content,
    "only the matching compaction exposes its own summary");
}

const [incoming, simple] = project({
  turns: [{ ...row, state: "completed", backend: "codex-headless", ended_at: end }],
  messages: [user, firstReply],
  turn_parts: { t1: [{ kind: "usage", preview: "12 in" }, { kind: "session", preview: "fresh" }] },
  context_dividers: [
    { kind: "handoff", message_id: user.message_id, sources: ["claude-headless"], target: "codex-headless" },
    { kind: "handoff", message_id: "outside-page", sources: ["codex-headless"], target: "claude-headless" },
  ],
});
assert(incoming.handoff?.target === "codex-headless" && !simple.handoff, "attach a transfer only to its receiving input");
assert(!showResponseActivity(simple), "time, model and internal session counters alone do not produce a work fold");
assert(showResponseActivity({ ...simple, parts: [{ kind: "tool", command: "ls" }] }), "visible work is expandable");
for (const state of ["running", "waiting_input", "failed", "cancelled", "interrupted"]) {
  assert(showResponseActivity({state, parts: []}), "keep actionable status without tool details: " + state);
}


const contractCode = "invalid_pending_interaction";
const roleFailure = "member channel_role cannot override its profile";
const invalidPart = {
  kind: "invalid_interaction", state: "committed", turn_id: "t1", attempt_id: "attempt1",
  preview: `option 1: ${roleFailure}; option 2: ${roleFailure}`, payload: { content: "private payload" },
};
for (const messages of [[user], [user, firstReply]]) {
  const renderFailure = (part: Record<string, unknown> | null, reason = contractCode) => {
    const turns = project({ ...history, messages,
      turns: [{ ...row, state: "failed", current_attempt_id: "attempt1", terminal_reason: reason }],
      turn_parts: part ? { t1: [part] } : {},
    });
    const reply = turns.find(turn => turn.turnId === row.turn_id && turn.role === "assistant");
    assert(reply?.state === "failed", "a rejected proposal stays failed");
    assert(!JSON.stringify(reply).includes("private") && !JSON.stringify(reply).includes(roleFailure),
      "invalid interaction drafts and raw validation errors never become visible process parts");
    return reply.errorMessage;
  };
  const hint = renderFailure(invalidPart);
  assert(hint?.includes(contractCode) && hint.includes("matching profile"), "the role mismatch explains recovery and retains its code");
  for (const part of [null, { ...invalidPart, attempt_id: "stale" }, { ...invalidPart, turn_id: "other" },
    { ...invalidPart, state: "streaming" }, { ...invalidPart, preview: invalidPart.preview + "; private error" },
    { ...invalidPart, preview: "unrelated reason" }]) {
    assert(renderFailure(part) === contractCode, "unverified errors cannot claim a role mismatch");
  }
  assert(renderFailure(invalidPart, "cancelled") === "cancelled", "another terminal code remains authoritative");
}

console.log("mainBotResponse.test.ts OK");
