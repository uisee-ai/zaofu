import type { RecentEvent } from "../../api/types";
import type { MainBotRenderedTurn } from "./types";

export interface ContextUsage {
  used: number | null;
  limit: number | null;
  estimated: boolean;
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}

function tokens(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

// A context window belongs to one provider/model since the latest reset.
// Billing totals across turns cannot tell us how full that window is.
export function currentContextUsage(
  turns: MainBotRenderedTurn[], provider: string, model: string | undefined,
  events: RecentEvent[], projectId: string, threadId: string,
): ContextUsage {
  let chars = 0;
  let latest: MainBotRenderedTurn | undefined;
  for (const turn of turns) {
    if (turn.dividerKind) {
      latest = undefined;
      chars = turn.dividerKind === "compact" ? turn.content.length : 0;
    } else {
      chars += turn.content.length;
      if (turn.role === "assistant") latest = turn;
    }
  }
  const matches = latest?.backend === provider && (!model || latest.model === model);
  // Durable chat records carry the model in the request; completion events carry native counters.
  const completed = matches && latest?.turnId && events.find(({ type, payload }) =>
    type === "agent.session.run.completed" && payload && payload.run_id === latest.turnId &&
    payload.project_id === projectId && payload.thread_id === threadId && payload.backend === provider);
  const usage = matches ? { ...record(latest?.usage), ...record(completed && completed.payload?.usage) } : {};
  const codex = record(usage.tokenUsage ?? usage);
  const used = tokens(usage.context_used_tokens) ?? tokens(record(codex.last).totalTokens);
  const limit = tokens(usage.context_window_tokens) ?? tokens(codex.modelContextWindow);
  return {
    used: used ?? (chars ? Math.ceil(chars / 3.5) : null),
    limit: limit || null,
    estimated: used === null && chars > 0,
  };
}
