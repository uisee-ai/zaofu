import { currentContextUsage } from "../src/components/main-bot/contextUsage.js";
import { chatTitle, type MainBotRenderedTurn } from "../src/components/main-bot/types.js";
import type { RecentEvent } from "../src/api/types.js";

function expectEqual(actual: unknown, expected: unknown) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(`Expected ${JSON.stringify(expected)}, received ${JSON.stringify(actual)}`);
  }
}

const turn: MainBotRenderedTurn = {
  id: "row", turnId: "run", backend: "codex-headless", model: "example", role: "assistant", content: "example",
  ts: "", state: "completed", parts: [],
};
const measured = { ...turn, usage: { context_used_tokens: 600, context_window_tokens: 1000 } };
const read = (turns: MainBotRenderedTurn[], events: RecentEvent[] = [], model = "example") =>
  currentContextUsage(turns, "codex-headless", model, events, "project", "thread");
expectEqual(read([]), { used: null, limit: null, estimated: false });
expectEqual(read([measured, { ...measured, usage: { context_used_tokens: 0, context_window_tokens: 750 } }]),
  { used: 0, limit: 750, estimated: false });
expectEqual(read([{ ...turn, usage: { total_tokens: 9000, input_tokens: 8000, output_tokens: 1000 } }]),
  { used: 2, limit: null, estimated: true });
expectEqual(read([measured], [], "other"), { used: 2, limit: null, estimated: true });
expectEqual(read([measured, { ...turn, dividerKind: "clear" }]), read([]));
expectEqual(read([measured, { ...turn, dividerKind: "compact" }]), { used: 2, limit: null, estimated: true });
const payload = { project_id: "project", thread_id: "thread", backend: turn.backend, run_id: turn.turnId,
  usage: { tokenUsage: { last: { totalTokens: 50 }, total: { totalTokens: 50000 }, modelContextWindow: 250 } } };
const event = { type: "agent.session.run.completed", payload };
expectEqual(read([turn], [event]), { used: 50, limit: 250, estimated: false });
for (const key of ["project_id", "thread_id", "run_id", "backend"]) {
  expectEqual(read([turn], [{ ...event, payload: { ...payload, [key]: "another" } }]), read([turn]));
}
const translate = (text: string) => text === "New chat" ? "新对话" : text;
expectEqual(chatTitle("Main Bot", "kanban:p", "p", translate), "新对话");
expectEqual(chatTitle("Main Bot", "custom", "p", translate), "Main Bot");
expectEqual(chatTitle("我的设计", "kanban:p", "p", translate), "我的设计");
console.log("mainBotContextUsage.test.ts OK");
