import type { WebChatTurn } from "../../api/types.js";
import type { AgentSessionRun, AgentSessionStatus, AgentSessionThread } from "./types.js";

export function durableRunStatus(run: AgentSessionRun, turn?: WebChatTurn): AgentSessionStatus | undefined {
  if (!turn || !["waiting_input", "completed", "failed", "cancelled", "interrupted"].includes(turn.state)) return undefined;
  if (Date.parse(run.updatedAt || "") > Date.parse(turn.updated_at)) return undefined;
  if (turn.state === "failed") return "failed";
  if (turn.state === "cancelled" || turn.state === "interrupted") return "cancelled";
  return "completed";
}

// Event history folds a reply into one text part. Runtime replay also includes
// every provider delta and the committed final_text, each with a different id.
function hydrateParts(run: AgentSessionRun, durable: WebChatTurn, parts: Record<string, unknown>[]) {
  const seen = new Set(run.parts.map(part => part.id));
  const historyReply = run.sourceEvents?.find(event => event.type === "kanban.agent.reply");
  const owner = run.memberId || historyReply?.payload?.member_id || "kanban-agent";
  const stale = Date.parse(run.updatedAt || "") > Date.parse(durable.updated_at);
  const replies = new Map<string, { text: string; final?: string; seq?: number }>();
  for (const raw of parts) {
    if (raw.turn_id && raw.turn_id !== run.id) continue;
    const partId = String(raw.part_id || raw.id || `durable-${raw.seq ?? seen.size}`);
    if (seen.has(partId)) continue;
    seen.add(partId);
    const payload = {
      ...(raw.refs && typeof raw.refs === "object" ? raw.refs : {}),
      ...(raw.payload && typeof raw.payload === "object" ? raw.payload : {}),
    } as Record<string, unknown>;
    const kind = String(raw.kind || payload.kind || "tool");
    const content = String(raw.content || raw.text || payload.content || payload.output || payload.text || raw.preview || "");
    const seq = typeof raw.seq === "number" ? raw.seq : undefined;
    if (kind === "text" || kind === "answer" || kind === "final_text") {
      if (!content || stale || (durable.current_attempt_id && raw.attempt_id && raw.attempt_id !== durable.current_attempt_id)) continue;
      const member = String(raw.member_id || payload.member_id || raw.agent_id || payload.agent_id || "");
      const speaker = member === owner ? "" : member;
      if (!speaker && historyReply) continue;
      const reply = replies.get(speaker) ?? { text: "", seq };
      if (kind === "text") reply.text += content;
      else reply.final = content;
      replies.set(speaker, reply);
      continue;
    }
    if (kind === "usage" || kind === "session") continue;
    if (kind === "status" && content === "running" && seen.has("status-started") && !payload.commentary_id) continue;
    const displayKind = kind === "thinking" || kind === "reasoning" ? "thinking"
      : kind === "status" || kind === "error" ? kind : "tool";
    run.parts.push({
      id: partId, runId: run.id, kind: displayKind,
      state: run.status === "failed" ? "failed" : "completed",
      title: String(raw.title || payload.title || raw.tool_name || payload.tool_name || payload.tool || displayKind),
      summary: String(raw.summary || payload.summary || payload.command || ""),
      content, seq,
      toolName: String(raw.tool_name || payload.tool_name || payload.tool || "") || undefined,
    });
  }
  for (const [speaker, reply] of replies) {
    const id = speaker ? `text:${speaker}` : "text";
    const existing = run.parts.find(part => part.id === id);
    if (existing) {
      // A committed answer can recover a dropped reply. Never append replay
      // deltas to a live stream, or replace a longer answer with its preview.
      if (reply.final && !existing.content?.startsWith(reply.final)) existing.content = reply.final;
      continue;
    }
    run.parts.push({
      id, runId: run.id, kind: "text", state: reply.final ? "completed" : run.status,
      title: speaker || "Response", content: reply.final ?? reply.text, seq: reply.seq,
    });
  }
}

// History pages may retain a start without its terminal event. Runtime facts
// settle those display fragments without inventing replies or answering cards.
export function reconcileDurableRuns(
  threads: Iterable<AgentSessionThread>,
  runtime: WebChatTurn[],
  durableTurnParts?: Record<string, Array<Record<string, unknown>>>,
): void {
  const byId = new Map(runtime.map(turn => [turn.turn_id, turn]));
  for (const thread of threads) for (const turn of thread.turns) for (const run of turn.runs) {
    const durable = byId.get(run.id);
    if (durable?.thread_id !== thread.id) continue;
    const persistedParts = durableTurnParts?.[run.id];
    if (Array.isArray(persistedParts)) hydrateParts(run, durable, persistedParts);
    const status = durableRunStatus(run, durable);
    if (!status) continue;
    run.status = status;
    for (const part of run.parts) {
      if (["streaming", "submitted"].includes(part.state)) part.state = status;
    }
    turn.cards = turn.cards.filter(card => card.runId !== run.id || !card.payload?.preparing);
    if (status === "cancelled") {
      for (const card of turn.cards) {
        if (card.runId !== run.id || !["waiting_input", "submitted"].includes(card.status || "")) continue;
        card.status = "cancelled";
        card.payload = { ...card.payload, resolution: "cancelled" };
      }
    }
  }
}
