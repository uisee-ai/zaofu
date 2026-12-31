import type { MainBotRenderedTurn, MainBotTurnPart } from "./types";

type Status = Pick<MainBotRenderedTurn, "state" | "waitingApproval" | "startedAt" | "endedAt" | "stoppedByUser">;

function elapsedTime(ms: number, live: boolean): string {
  if (!Number.isFinite(ms) || ms < 0) return "";
  if (!live && ms < 1000) return Math.max(1, Math.round(ms)) + "ms";
  if (!live && ms < 10000) return Math.round(ms / 100) / 10 + "s";
  const total = live ? Math.floor(ms / 1000) : Math.round(ms / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  const seconds = total % 60;
  const units = [];
  if (hours) units.push(hours + "h");
  if (minutes) units.push(minutes + "m");
  if (!hours || minutes || seconds) units.push(seconds + "s");
  return units.join(" ");
}

// Simplify only the display name. The detail view keeps the provider's exact command.
export function displayCommand(command: string): string {
  const raw = command.trim();
  return raw.match(/^(?:\/(?:usr\/)?bin\/)?(?:ba|z)?sh\s+-l?c\s+(['"])([\s\S]*)\1$/)?.[2] || raw;
}

export function commandProgram(command: string): string {
  // The transport caps command previews, so a long shell wrapper may
  // have lost its closing quote. Only use the inner word for the label.
  const inner = displayCommand(command).replace(/^(?:\/(?:usr\/)?bin\/)?(?:ba|z)?sh\s+-l?c\s+['"]/, "");
  const word = inner.split(/[\s;&|]/, 1)[0].split("/").at(-1) ?? "";
  return /^[\w.+-]+$/.test(word) ? word : "";
}

export function activityGroups(parts: MainBotTurnPart[]) {
  const groups: MainBotTurnPart[][] = [];
  for (const part of parts) {
    const last = groups.at(-1);
    const previous = last?.[0];
    const repeatedTool = !part.command && !previous?.command && part.kind !== "status"
      && !!part.tool_name && previous?.tool_name === part.tool_name && previous.kind !== "status";
    if (last && ((part.command && previous?.command) || repeatedTool)) last.push(part);
    else groups.push([part]);
  }
  return groups;
}

// A saved tool_use is committed to storage before its result arrives.
// A terminal turn or a later note must never leave an old spinner behind.
export function runningActions(turn: Pick<MainBotRenderedTurn, "state" | "parts" | "content">) {
  if (!["running", "streaming"].includes(turn.state) || turn.content) return [];
  return turn.parts.filter((part, index) => {
    if (part.kind === "status" || part.kind === "tool_result") return false;
    if (["running", "streaming", "in_progress"].includes(part.status || "")) return true;
    return part.status === "committed" && /^tool(_use|_call)?$/.test(part.kind)
      && (part.kind === "tool_use" || index === turn.parts.length - 1);
  });
}

export function activityLabel(part: MainBotTurnPart) {
  const name = part.title || part.tool_name || "";
  if (/^(exec_command|shell_command|bash)$/i.test(name)) return "Shell";
  if (/^(patch_apply|apply_patch|fileChange)$/i.test(name)) return "Edit";
  if (name === "js") return "JavaScript";
  if (/^(read_file|read)$/i.test(name)) return "Read";
  if (/^(write_file|write)$/i.test(name)) return "Write";
  if (!name || /^(mcp_tool|tool|tool_call)$/i.test(name)) return "Tool call";
  return name;
}

export function responseStatus(turn: Status, now = Date.now()) {
  const state = turn.state.toLowerCase();
  const active = state === "running" || state === "streaming";
  const start = Date.parse(turn.startedAt || "");
  const end = active ? now : Date.parse(turn.endedAt || "");
  const elapsed = elapsedTime(end - start, active);
  if (active) return { tone: "active", label: elapsed ? "Working for" : "Working...", elapsed };
  switch (state) {
    case "submitted": return { tone: "pending", label: "Submitted" };
    case "queued": return { tone: "pending", label: "Queued" };
    case "claimed": return { tone: "pending", label: "Preparing" };
    case "resume_queued": return { tone: "pending", label: "Waiting to resume" };
    case "retry_wait": return { tone: "pending", label: "Waiting to retry" };
    case "waiting_input":
      return { tone: "waiting", label: turn.waitingApproval ? "Waiting for your approval" : "Waiting for your input" };
    case "failed": return { tone: "failed", label: "Failed", elapsed };
    case "cancelled":
      if (turn.stoppedByUser) {
        return { tone: "stopped", label: elapsed ? "You stopped after" : "You stopped this response", elapsed };
      }
      return { tone: "stopped", label: "Stopped", elapsed };
    case "interrupted":
    case "abandoned": return { tone: "stopped", label: "Interrupted", elapsed };
    case "completed":
      return { tone: "settled", label: elapsed ? "Worked for" : "Worked", elapsed };
  }
  return { tone: "settled", label: "Response details" };
}

export function showResponseActivity(turn: Pick<MainBotRenderedTurn, "state" | "parts">): boolean {
  return turn.state.toLowerCase() !== "completed" || turn.parts.length > 0;
}

export function projectResult(part: MainBotTurnPart) {
  const data = part.payload?.tool_feedback;
  return data && typeof data === "object" ? data as Record<string, unknown> : {};
}

// Success elsewhere in a response is not evidence for this specific attempt.
export function recoveredCalls(parts: MainBotTurnPart[]) {
  const resolved = new Set<MainBotTurnPart>();
  const previous = new Map<string, MainBotTurnPart>();
  for (const part of parts) {
    const id = part.payload?.tool_call_id;
    if (typeof id !== "string" || !id || !["read_skill", "project_shell"].includes(part.tool_name || "")) continue;
    const retry = projectResult(part).retry_of;
    const earlier = typeof retry === "string" && retry !== id ? previous.get(retry) : undefined;
    if (part.status === "completed" && earlier?.status === "failed" && earlier.tool_name === part.tool_name) {
      resolved.add(earlier);
    }
    previous.set(id, part);
  }
  return resolved;
}
