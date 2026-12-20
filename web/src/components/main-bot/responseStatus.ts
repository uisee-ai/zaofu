import { formatElapsed } from "../agent-session/liveRunIndicator.js";
import type { MainBotRenderedTurn } from "./types";

type Status = Pick<MainBotRenderedTurn, "state" | "waitingApproval" | "startedAt" | "endedAt">;

export function responseStatus(turn: Status, now = Date.now()) {
  const state = turn.state.toLowerCase();
  const active = state === "running" || state === "streaming";
  const start = Date.parse(turn.startedAt || "");
  const end = active ? now : Date.parse(turn.endedAt || "");
  const elapsed = Number.isFinite(start) && Number.isFinite(end) && end >= start
    ? formatElapsed((end - start) / 1000) : "";
  if (active) return { tone: "active", label: "Working", elapsed };
  switch (state) {
    case "submitted": return { tone: "pending", label: "Submitted" };
    case "queued": return { tone: "pending", label: "Queued" };
    case "claimed": return { tone: "pending", label: "Preparing" };
    case "resume_queued": return { tone: "pending", label: "Waiting to resume" };
    case "retry_wait": return { tone: "pending", label: "Waiting to retry" };
    case "waiting_input":
      return { tone: "waiting", label: turn.waitingApproval ? "Waiting for your approval" : "Waiting for your input" };
    case "failed": return { tone: "failed", label: "Failed", elapsed };
    case "cancelled": return { tone: "stopped", label: "Stopped", elapsed };
    case "interrupted":
    case "abandoned": return { tone: "stopped", label: "Interrupted", elapsed };
    case "completed":
      if (elapsed) return { tone: "settled", label: "Worked for", elapsed };
  }
  return { tone: "settled", label: "Response details" };
}

export function showResponseActivity(turn: Pick<MainBotRenderedTurn, "state" | "parts">): boolean {
  return turn.state.toLowerCase() !== "completed" || turn.parts.length > 0;
}
