import type { MainBotCheckpoint } from "../../api/mainBotClient";
import type { RecentEvent, WebChatRuntime } from "../../api/types";
import type { ComposerChip, MainBotRenderedTurn, MainBotTurnPart } from "./types";

export function quoteChip(
  source: "work-item" | "term-quote", attachmentScope: string, label: string, value: string,
): ComposerChip {
  return {
    id: `${source}:${Date.now()}`, kind: "quote", attachmentScope,
    label, detail: value.slice(0, 120), value,
  };
}

export interface SerializedComposerPayload {
  composedMessage: string;
  imageInputs: Array<{ artifact_ref?: string; data_url?: string; mime_type?: string; name?: string }>;
  attachmentsPayload: Array<Record<string, unknown>>;
}

export function serializeComposerChips(
  rawText: string,
  chips: ComposerChip[],
): SerializedComposerPayload {
  const textAttachments: string[] = [];
  const imageInputs: SerializedComposerPayload["imageInputs"] = [];
  const attachmentsPayload: Array<Record<string, unknown>> = [];

  for (const chip of chips) {
    if (chip.kind === "image") {
      imageInputs.push({
        artifact_ref: chip.artifactRef,
        data_url: chip.artifactRef ? undefined : chip.dataUrl,
        mime_type: chip.mimeType || "image/png",
        name: chip.label,
      });
      attachmentsPayload.push({
        kind: "image",
        name: chip.label,
        artifact_ref: chip.artifactRef,
        mime_type: chip.mimeType,
      });
    } else if (chip.kind === "review_notes" || chip.kind === "large_paste" || chip.kind === "quote") {
      textAttachments.push(chip.value);
    } else if (chip.kind === "secret") {
      textAttachments.push(`Secret reference (${chip.label}): ${chip.value}`);
    } else if (chip.kind === "file") {
      attachmentsPayload.push({ kind: "file", path: chip.value });
    } else if (chip.kind === "task") {
      attachmentsPayload.push({ kind: "task", task_id: chip.value });
    }
  }

  return {
    composedMessage: [rawText, ...textAttachments].filter(Boolean).join("\n\n")
      || chips.map((chip) => chip.label).join(", "),
    imageInputs,
    attachmentsPayload,
  };
}

export interface LiveStreamOverlay {
  turnId: string;
  threadId: string;
  backend: string;
  text: string;
  parts: MainBotTurnPart[];
  startedAt: string;
  updatedAt: string;
}

const NON_PROCESS_PART_KINDS = new Set([
  "text",
  "final_text",
  "commentary",
  "answer",
  "assistant",
  "assistant_text",
  "reply",
  "status",
  "delta",
  "message",
  "final",
  "result",
  "usage",
  "session",
  "meta",
  "metadata",
  "summary",
  "complete",
  "completed",
  "turn_result",
  "output",
]);

const TERMINAL_TURN_STATES = new Set([
  "completed",
  "failed",
  "cancelled",
  "abandoned",
  "interrupted",
]);

function isControlJsonEnvelope(candidate: string): boolean {
  const trimmed = candidate.trim();
  if (!trimmed.startsWith("{") || !trimmed.endsWith("}")) return false;
  try {
    const parsed = JSON.parse(trimmed) as Record<string, unknown> | null;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return false;
    return Boolean(
      (parsed.plan_request && typeof parsed.plan_request === "object")
      || (parsed.input_request && typeof parsed.input_request === "object")
      || (parsed.action_proposal && typeof parsed.action_proposal === "object"),
    );
  } catch {
    return false;
  }
}

export function sanitizeAssistantControlReply(raw: string, confirmationCue = "Structured confirmation options are ready below."): string {
  if (!raw || (!raw.includes("plan_request") && !raw.includes("action_proposal") && !raw.includes("input_request"))) {
    return raw;
  }
  let strippedAny = false;
  let cleaned = raw
    .replace(/```(?:json)?\s*([\s\S]*?)```/gi, (block, body: string) => {
      if (isControlJsonEnvelope(body)) {
        strippedAny = true;
        return "";
      }
      return block;
    })
    .trim();
  if (isControlJsonEnvelope(cleaned)) {
    strippedAny = true;
    cleaned = "";
  } else {
    const start = cleaned.indexOf("{");
    const end = cleaned.lastIndexOf("}");
    if (start >= 0 && end > start && isControlJsonEnvelope(cleaned.slice(start, end + 1))) {
      strippedAny = true;
      cleaned = `${cleaned.slice(0, start)}${cleaned.slice(end + 1)}`.trim();
    }
  }
  cleaned = cleaned.replace(/\n{3,}/g, "\n\n").trim();
  if (strippedAny && !cleaned) {
    return confirmationCue;
  }
  return cleaned;
}

function isProcessPart(part: MainBotTurnPart): boolean {
  const kind = String(part.kind || "").trim().toLowerCase();
  if (kind === "status" && part.payload?.commentary_id) return !!part.content;
  if (!kind || /think|reason/.test(kind) || NON_PROCESS_PART_KINDS.has(kind)) return false;
  const hasDetail = Boolean(
    (part.title || "").trim()
    || (part.tool_name || "").trim()
    || (part.command || "").trim()
    || (part.file_path || "").trim()
    || (part.content || "").trim()
    || (part.text || "").trim(),
  );
  return hasDetail;
}

function coalesceProcessParts(rawParts: MainBotTurnPart[]): MainBotTurnPart[] {
  const out: MainBotTurnPart[] = [];
  const calls = new Map<string, MainBotTurnPart>();
  for (const part of rawParts) {
    const kind = String(part.kind || "").toLowerCase();
    const visible = isProcessPart(part);
    // An empty result still closes its call, but is not a new visible action.
    if (!visible && kind !== "tool_result") continue;
    if (kind === "status") {
      const prev = out.at(-1);
      if (prev && prev.payload?.commentary_id === part.payload?.commentary_id) {
        prev.content = (prev.content || "") + part.content;
        prev.created_at = part.created_at;
      } else out.push({ ...part });
      continue;
    }
    const id = String(part.payload?.tool_call_id || "");
    const target = id ? calls.get(id) : kind === "tool_result"
      ? [...out].reverse().find(p => /^tool(_use|_call)?$/.test(p.kind)
          && !p.payload?.tool_call_id && !["failed", "completed", "cancelled"].includes(p.status || ""))
      : undefined;
    if (target) {
      if (part.command) target.command ||= part.command;
      if (part.file_path) target.file_path ||= part.file_path;
      // Never reopen a durable result with an earlier live "started" event.
      if (kind === "tool_result" || part.payload?.result) {
        const snippet = (part.content || part.text || "").trim();
        if (snippet && !target.content?.includes(snippet)) {
          target.content = [target.content, snippet].filter(Boolean).join("\n");
        }
        if (target.status !== "failed") target.status = part.status === "committed" ? "completed" : part.status;
        if (part.payload?.tool_feedback && target.status === part.status) {
          target.payload = { ...target.payload, tool_feedback: part.payload.tool_feedback };
        }
        target.state = target.status;
        target.created_at = part.created_at || target.created_at;
      }
      continue;
    }
    if (!visible) continue;
    if (id) {
      const call = { ...part };
      calls.set(id, call);
      out.push(call);
      continue;
    }
    out.push({ ...part });
  }
  // The provider may send its browser UI directive as a public delta.
  // Only suppress standalone directives, never a user's quoted example.
  return out.filter(part => {
    if (part.kind !== "status") return true;
    const text = part.content?.trim() || "";
    return !("::browser-complete{".startsWith(text) || /^::browser-complete\{[^}\n]*\}?$/.test(text));
  });
}

// A refresh and the live bus can contain different prefixes of the same public
// paragraph. Never concatenate overlapping snapshots or replace a full note with a tail.
function mergeActivity(saved: MainBotTurnPart[], live: MainBotTurnPart[]) {
  const merged = [...saved];
  for (const part of live) {
    const index = part.kind === "status" ? saved.findIndex(p => p.kind === "status"
      && p.payload?.commentary_id === part.payload?.commentary_id) : -1;
    if (index >= 0) {
      const note = saved[index];
      if (part.content?.startsWith(note.content || "")) {
        merged[index] = { ...note, content: part.content, created_at: part.created_at };
      }
    } else if (part.payload?.tool_call_id || !saved.some(p => p.part_id === part.part_id)) {
      merged.push(part);
    }
  }
  return coalesceProcessParts(merged);
}

export function applyLiveStreamEvent(
  current: LiveStreamOverlay | null,
  event: RecentEvent,
  activeThreadId: string,
): LiveStreamOverlay | null {
  const payload = (event.payload && typeof event.payload === "object"
    ? event.payload
    : {}) as Record<string, unknown>;
  const eventThreadId = String(
    payload.thread_id || payload.thread_key || payload.session_thread_id || "",
  ).trim();
  if (eventThreadId && activeThreadId && eventThreadId !== activeThreadId) {
    return current;
  }

  const turnId = String(payload.turn_id || payload.run_id || current?.turnId || "live-turn");
  const backend = String(payload.backend || current?.backend || "");
  const ts = String(event.ts || new Date().toISOString());

  if (
    event.type === "kanban.agent.reply"
    || event.type === "kanban.agent.turn.completed"
    || event.type === "kanban.agent.message.completed"
    || event.type === "kanban.agent.turn.failed"
    || event.type === "agent.session.run.completed"
    || event.type === "agent.session.run.failed"
    || event.type === "agent.session.run.cancelled"
  ) {
    return current && current.turnId !== turnId ? current : null;
  }

  // Consume strictly ONE canonical delta family (kanban.agent.*) so chunks are never doubled
  if (
    event.type !== "kanban.agent.message.delta"
    && event.type !== "kanban.agent.turn.delta"
  ) {
    return current;
  }

  const kind = String(
    payload.message_type || payload.delta_kind || payload.part_kind || payload.kind || "text",
  ).toLowerCase();
  // Never append status heartbeats ("running", "Preparing...") to assistant prose
  const noteId = kind === "status" && typeof payload.commentary_id === "string" && payload.commentary_id;
  if ((kind === "status" && !noteId) || kind === "heartbeat") {
    return current;
  }

  const base: LiveStreamOverlay =
    current && current.turnId === turnId
      ? { ...current, parts: [...current.parts], updatedAt: ts, backend: backend || current.backend }
      : {
          turnId,
          threadId: activeThreadId,
          backend,
          text: "",
          parts: [],
          startedAt: ts,
          updatedAt: ts,
        };

  const chunk = String(payload.delta || payload.text || payload.content || payload.chunk || "");
  if (noteId) {
    const last = base.parts.at(-1);
    if (last?.kind === "status" && last.payload?.commentary_id === noteId) {
      base.parts[base.parts.length - 1] = { ...last, content: (last.content || "") + chunk, created_at: ts };
    } else if (chunk) {
      base.parts.push({ kind: "status", part_id: `note-${noteId}`, created_at: ts,
        payload: { commentary_id: noteId }, content: chunk });
    }
    return base;
  }
  const toolName = String(payload.tool_name || payload.tool || "");
  const input = payload.input as Record<string, unknown> | undefined;
  const command = String(payload.command || payload.cmd || input?.command || input?.cmd || "").slice(0, 240);
  const filePath = String(payload.file_path || payload.path || input?.file_path || input?.path || "").slice(0, 240);

  if (kind === "thinking" || kind === "reasoning") {
    const existingIdx = base.parts.findIndex((p) => p.part_id === `live-thinking-${turnId}`);
    if (existingIdx >= 0) {
      const prev = base.parts[existingIdx];
      base.parts[existingIdx] = { ...prev, content: (prev.content || "") + chunk, text: (prev.text || "") + chunk };
    } else if (chunk) {
      base.parts.push({
        part_id: `live-thinking-${turnId}`,
        kind: "thinking",
        title: "Reasoning",
        content: chunk,
        text: chunk,
        status: "streaming",
        state: "streaming",
      });
    }
    return base;
  }

  if (kind.includes("tool") || kind === "command" || Boolean(toolName)) {
    const lastOpen = kind === "tool_result" && [...base.parts].reverse().find(part => part.kind === "tool"
      && !part.payload?.tool_call_id && !part.payload?.result && (!toolName || toolName === part.tool_name));
    const partId = String(payload.tool_call_id || payload.part_id || (lastOpen && lastOpen.part_id)
      || `live-tool-${base.parts.length}`);
    const existingIdx = base.parts.findIndex((p) => p.part_id === partId);
    const previous = base.parts[existingIdx];
    const state = String(payload.status || payload.state || (kind === "tool_result" ? "completed" : "streaming"));
    const nextPart: MainBotTurnPart = {
      part_id: partId,
      kind: "tool",
      created_at: ts,
      payload: { tool_call_id: payload.tool_call_id, result: kind === "tool_result",
        tool_feedback: payload.tool_feedback ?? previous?.payload?.tool_feedback },
      title: String(payload.title || toolName || previous?.title || "Tool"),
      tool_name: toolName || previous?.tool_name,
      command: command || previous?.command,
      file_path: filePath || previous?.file_path,
      summary: String(payload.summary || command || filePath || previous?.summary || ""),
      content: (previous?.content || "") + (chunk || String(payload.output || "").slice(0, 2000)),
      status: state,
      state,
    };
    if (existingIdx >= 0) base.parts[existingIdx] = nextPart;
    else base.parts.push(nextPart);
    return base;
  }

  if (kind === "text" || kind === "answer" || kind === "assistant_text") {
    if (chunk) base.text += chunk;
    return base;
  }

  return current;
}

function terminalReason(runtime: WebChatRuntime | null, turn?: WebChatRuntime["turns"][number]): string {
  const reason = turn?.terminal_reason || "";
  if (!turn || turn.state !== "failed" || reason !== "invalid_pending_interaction") return reason;
  // The settlement appends a committed validation part to the failed attempt.
  // Never interpolate a model draft or raw validation text into the timeline.
  const parts = runtime?.turn_parts?.[turn.turn_id];
  const part = Array.isArray(parts) ? parts.at(-1) : undefined;
  if (part?.kind !== "invalid_interaction" || part.state !== "committed" || part.turn_id !== turn.turn_id
    || !turn.current_attempt_id || part.attempt_id !== turn.current_attempt_id || typeof part.preview !== "string") return reason;
  const mismatch = /^(?:option [1-9][0-9]*: )?member channel_role cannot override its profile$/;
  return part.preview.split("; ").every(line => mismatch.test(line))
    ? "Channel role mismatch. Choose a matching profile and preview again. (invalid_pending_interaction)"
    : reason;
}

export function parseTurnPartsMap(
  runtime: WebChatRuntime | null,
): Record<string, MainBotTurnPart[]> {
  const raw = (runtime as (WebChatRuntime & { turn_parts?: Record<string, unknown[]> }) | null)?.turn_parts;
  if (!raw || typeof raw !== "object") return {};
  const result: Record<string, MainBotTurnPart[]> = {};
  for (const [turnId, list] of Object.entries(raw)) {
    if (!Array.isArray(list)) continue;
    result[turnId] = list
      .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
      .filter(item => item.kind !== "invalid_interaction")
      .map((item, idx) => {
        const rawPayload = (item.payload && typeof item.payload === "object"
          ? item.payload
          : {}) as Record<string, unknown>;
        const rawRefs = (item.refs && typeof item.refs === "object"
          ? item.refs
          : {}) as Record<string, unknown>;
        const payload: Record<string, unknown> = { ...rawRefs, ...rawPayload };
        const preview = String(item.preview || "");
        return {
          part_id: String(item.part_id || item.id || `${turnId}-${idx}`),
          seq: typeof item.seq === "number" ? item.seq : idx,
          kind: String(item.kind || payload.kind || "tool"),
          title: String(item.title || payload.title || item.tool_name || payload.tool_name || payload.tool || ""),
          summary: String(item.summary || payload.summary || ""),
          content: String(
            item.content || item.text || payload.content || payload.output || payload.text || preview,
          ),
          text: String(item.text || payload.text || preview),
          tool_name: String(item.tool_name || payload.tool_name || payload.tool || ""),
          status: String(payload.tool_outcome || item.status || payload.status || item.state
            || (item.kind === "tool_use" ? "committed" : "completed")),
          state: String(item.state || item.status || "completed"),
          command: String(item.command || payload.command || payload.cmd || ""),
          file_path: String(item.file_path || payload.file_path || payload.path || ""),
          payload,
          created_at: String(item.created_at || ""),
        };
      });
  }
  return result;
}

export function buildRenderedTurns(
  runtime: WebChatRuntime | null,
  checkpoints: MainBotCheckpoint[],
  localDividers: MainBotRenderedTurn[],
  optimisticTurns: MainBotRenderedTurn[],
  liveStream: LiveStreamOverlay | null = null,
  confirmationCue?: string,
): MainBotRenderedTurn[] {
  const out: MainBotRenderedTurn[] = [];
  const partsByTurn = parseTurnPartsMap(runtime);
  const checkpointByTurn = new Map(checkpoints.map((c) => [c.turn_id, c.checkpoint_id]));

  const messages = runtime?.messages ?? [];
  const turns = runtime?.turns ?? [];
  const turnById = new Map(turns.map((t) => [t.turn_id, t]));
  const consumedTurnIds = new Set<string>();
  const approvals = new Set(runtime?.interactions?.filter(item =>
    item.status === "pending" && (item.kind === "tool_approval" || item.kind === "action_approval")
  ).map(item => item.turn_id));
  const timing = (turn: WebChatRuntime["turns"][number]) => ({
    startedAt: turn.started_at,
    endedAt: turn.ended_at,
    waitingApproval: approvals.has(turn.turn_id),
    stoppedByUser: turn.state === "cancelled"
      && (turn.terminal_reason === "operator_cancel" || turn.terminal_reason === "operator_force_stop"),
  });

  // A resumed turn can produce several messages. Only its latest reply owns the clock and diff.
  // Never attribute work by position: the message and turn windows paginate independently.
  const replyIds = new Map<string, string>();
  for (const [turnId, parts] of Object.entries(partsByTurn)) {
    for (const part of parts) {
      if (part.kind === "final_text" && part.payload?.message_id) {
        replyIds.set(String(part.payload.message_id), turnId);
      }
    }
  }
  for (const msg of [...messages].reverse()) {
    const msgRec = msg as unknown as Record<string, unknown>;
    const refs: Record<string, unknown> = {
      ...((msg.refs && typeof msg.refs === "object" ? msg.refs : {}) as Record<string, unknown>),
    };
    const attRefs = Array.isArray(msgRec.attachment_refs) ? msgRec.attachment_refs : [];
    for (const att of attRefs) {
      if (att && typeof att === "object") {
        Object.assign(refs, att as Record<string, unknown>);
      }
    }

    const dividerKind =
      refs.kind === "compact_summary" || refs.divider === "compact"
        ? "compact"
        : refs.divider === "clear"
          ? "clear"
          : refs.divider === "rewind"
            ? "rewind"
            : undefined;

    if (msg.role === "system" && dividerKind) {
      out.push({
        id: msg.message_id,
        role: "system",
        content: msg.content || "",
        ts: msg.created_at || "",
        state: "completed",
        parts: [],
        dividerKind,
        messageId: msg.message_id,
      });
      continue;
    }

    const linkedTurnId = String(refs.turn_id || replyIds.get(msg.message_id) || "");
    const linkedTurn = msg.role === "assistant" && !msg.inherited && !consumedTurnIds.has(linkedTurnId)
      ? turnById.get(linkedTurnId) : undefined;
    if (linkedTurn) consumedTurnIds.add(linkedTurn.turn_id);
    const processParts = linkedTurn ? coalesceProcessParts(partsByTurn[linkedTurn.turn_id] ?? []) : [];

    const linkedRec = (linkedTurn ?? null) as unknown as Record<string, unknown> | null;
    const linkedMeta = (linkedRec?.metadata && typeof linkedRec.metadata === "object"
      ? linkedRec.metadata
      : {}) as Record<string, unknown>;

    out.push({
      id: msg.message_id,
      turnId: linkedTurn?.turn_id || (msg.role === "user" ? linkedTurnId || undefined : undefined),
      ...(linkedTurn && timing(linkedTurn)),
      role: msg.role === "user" ? "user" : msg.role === "system" ? "system" : "assistant",
      content: msg.role === "assistant" ? sanitizeAssistantControlReply(msg.content || "", confirmationCue) : (msg.content || ""),
      ts: msg.created_at || "",
      state: String(linkedTurn?.state || "completed"),
      backend: linkedTurn?.backend || String(refs.backend || ""),
      model: String(linkedMeta.model || linkedTurn?.request?.payload?.model || refs.model || ""),
      parts: processParts,
      usage: linkedMeta.usage as Record<string, unknown> | undefined,
      messageId: msg.message_id,
      checkpointId: linkedTurn ? checkpointByTurn.get(linkedTurn.turn_id) : undefined,
      errorMessage: String(
        terminalReason(runtime, linkedTurn) || linkedMeta.error || linkedRec?.error_message || "",
      ),
    });
  }

  out.reverse();

  for (const turn of turns) {
    if (consumedTurnIds.has(turn.turn_id)) continue;
    const rawParts = partsByTurn[turn.turn_id] ?? [];
    const textParts = rawParts
      .filter((p) => p.kind === "text" || p.kind === "answer" || p.kind === "assistant_text")
      .map((p) => p.content || p.text || "")
      .filter(Boolean);
    const processParts = coalesceProcessParts(rawParts);
    const turnRec = turn as unknown as Record<string, unknown>;
    const meta = (turnRec.metadata && typeof turnRec.metadata === "object"
      ? turnRec.metadata
      : {}) as Record<string, unknown>;
    const summaryText =
      textParts.join("") || String(meta.answer || meta.summary || meta.final_text || "");
    const turnState = String(turn.state || "completed").toLowerCase();
    if (
      !summaryText.trim()
      && processParts.length === 0
      && turnState === "completed"
    ) {
      continue;
    }
    if (
      summaryText.trim()
      && turnState === "completed"
      && out.some((m) => m.role === "assistant" && !m.turnId && m.content.trim() === summaryText.trim())
    ) {
      continue;
    }
    const promptText = String(meta.prompt || meta.user_message || "");

    if (promptText && !messages.some((m) => m.role === "user" && m.content === promptText)) {
      out.push({
        id: `prompt-${turn.turn_id}`,
        role: "user",
        content: promptText,
        ts: turn.created_at || "",
        state: "completed",
        parts: [],
      });
    }

    out.push({
      id: `turn-${turn.turn_id}`,
      turnId: turn.turn_id,
      ...timing(turn),
      role: "assistant",
      content: sanitizeAssistantControlReply(summaryText, confirmationCue),
      ts: turn.updated_at || turn.created_at || "",
      state: String(turn.state || "completed"),
      backend: turn.backend,
      model: String(meta.model || turn.request?.payload?.model || ""),
      parts: processParts,
      usage: meta.usage as Record<string, unknown> | undefined,
      checkpointId: checkpointByTurn.get(turn.turn_id),
      errorMessage: String(terminalReason(runtime, turn) || meta.error || turnRec.error_message || ""),
    });
  }

  // Handoffs annotate their receiving prompt. Unlike clear, they never reset context usage.
  const prompts = new Map(out.filter(item => item.role === "user").map(item => [item.messageId, item]));
  for (const divider of runtime?.context_dividers ?? []) {
    if (divider.kind === "handoff") {
      const prompt = prompts.get(divider.message_id);
      if (prompt) prompt.handoff = { sources: divider.sources, target: divider.target };
      continue;
    }
    out.push({
      id: divider.id, role: "system", content: divider.summary, ts: divider.created_at,
      state: "completed", parts: [], dividerKind: divider.kind,
    });
  }
  const merged = [...out, ...localDividers, ...optimisticTurns];
  const liveTurnPersisted = liveStream
    ? turns.find((t) => t.turn_id === liveStream.turnId)
    : undefined;
  // A stale delta cannot reopen a paused or already settled turn.
  const canStream = !liveTurnPersisted || ["streaming", "running", "claimed"].includes(liveTurnPersisted.state);
  if (liveStream && canStream && (!runtime || liveStream.threadId === runtime.thread_id)
      && (liveStream.text || liveStream.parts.length > 0)) {
    const existingIdx = merged.findIndex(
      (t) => t.role === "assistant" && t.turnId && t.turnId === liveStream.turnId,
    );
    if (existingIdx >= 0) {
      const existing = merged[existingIdx];
      if (!TERMINAL_TURN_STATES.has(String(existing.state || "").toLowerCase())) {
        merged[existingIdx] = {
          ...existing,
          state: "streaming",
          content: existing.content.startsWith(liveStream.text) ? existing.content : liveStream.text,
          parts: liveStream.parts.length ? mergeActivity(existing.parts, liveStream.parts) : existing.parts,
        };
      }
    } else {
      merged.push({
        id: `live-${liveStream.turnId}`,
        turnId: liveStream.turnId,
        role: "assistant",
        content: liveStream.text,
        ts: liveStream.updatedAt || liveStream.startedAt,
        startedAt: liveStream.startedAt,
        state: "streaming",
        backend: liveStream.backend,
        parts: coalesceProcessParts(liveStream.parts),
      });
    }
  }
  const waiting = new Set(runtime?.interactions?.filter(item => item.status === "pending"
    && ["ask_user", "tool_approval", "action_approval"].includes(item.kind)).map(item => item.turn_id));
  for (const row of merged) {
    if (row.role === "assistant" && row.turnId && waiting.has(row.turnId) && !TERMINAL_TURN_STATES.has(row.state)) {
      row.state = "waiting_input";
    }
  }
  merged.sort((a, b) => String(a.ts || "").localeCompare(String(b.ts || "")));
  return merged;
}
