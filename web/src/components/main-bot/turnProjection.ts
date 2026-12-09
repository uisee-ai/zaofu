import type { MainBotCheckpoint } from "../../api/mainBotClient";
import type { WebChatRuntime } from "../../api/types";
import type { MainBotRenderedTurn, MainBotTurnPart } from "./types";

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
          status: String(item.status || item.state || payload.status || "completed"),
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
): MainBotRenderedTurn[] {
  const out: MainBotRenderedTurn[] = [];
  const partsByTurn = parseTurnPartsMap(runtime);
  const checkpointByTurn = new Map(checkpoints.map((c) => [c.turn_id, c.checkpoint_id]));

  const messages = runtime?.messages ?? [];
  const turns = runtime?.turns ?? [];
  const turnById = new Map(turns.map((t) => [t.turn_id, t]));
  const consumedTurnIds = new Set<string>();
  const chronologicalTurns = [...turns].sort((a, b) =>
    String(a.created_at || "").localeCompare(String(b.created_at || "")),
  );

  for (const msg of messages) {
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

    const linkedTurnId = String(refs.turn_id || "");
    let linkedTurn = linkedTurnId ? turnById.get(linkedTurnId) : undefined;
    // Fallback chronological 1:1 pairing for persisted assistant turns without explicit turn_id ref
    if (!linkedTurn && msg.role === "assistant") {
      linkedTurn = chronologicalTurns.find((t) => !consumedTurnIds.has(t.turn_id));
    }
    if (linkedTurn) consumedTurnIds.add(linkedTurn.turn_id);

    const rawParts = linkedTurn ? partsByTurn[linkedTurn.turn_id] ?? [] : [];
    const touchedFiles = rawParts
      .map((p) => p.file_path)
      .filter((p): p is string => Boolean(p && p.trim()));

    const linkedRec = (linkedTurn ?? null) as unknown as Record<string, unknown> | null;
    const linkedMeta = (linkedRec?.metadata && typeof linkedRec.metadata === "object"
      ? linkedRec.metadata
      : {}) as Record<string, unknown>;

    out.push({
      id: msg.message_id,
      turnId: linkedTurn?.turn_id || linkedTurnId || undefined,
      role: msg.role === "user" ? "user" : msg.role === "system" ? "system" : "assistant",
      content: msg.content || "",
      ts: msg.created_at || "",
      state: String(linkedTurn?.state || "completed"),
      backend: linkedTurn?.backend || String(refs.backend || ""),
      model: String(linkedMeta.model || refs.model || ""),
      parts: rawParts,
      usage: linkedMeta.usage as Record<string, unknown> | undefined,
      messageId: msg.message_id,
      checkpointId: linkedTurn ? checkpointByTurn.get(linkedTurn.turn_id) : undefined,
      touchedFiles: Array.from(new Set(touchedFiles)),
      errorMessage: String(
        linkedTurn?.terminal_reason || linkedMeta.error || linkedRec?.error_message || "",
      ),
    });
  }

  for (const turn of turns) {
    if (consumedTurnIds.has(turn.turn_id)) continue;
    const rawParts = partsByTurn[turn.turn_id] ?? [];
    const textParts = rawParts
      .filter((p) => p.kind === "text" || p.kind === "answer" || p.kind === "assistant_text")
      .map((p) => p.content || p.text || "")
      .filter(Boolean);
    const processParts = rawParts.filter(
      (p) => p.kind !== "text" && p.kind !== "answer" && p.kind !== "assistant_text",
    );
    const turnRec = turn as unknown as Record<string, unknown>;
    const meta = (turnRec.metadata && typeof turnRec.metadata === "object"
      ? turnRec.metadata
      : {}) as Record<string, unknown>;
    const summaryText =
      textParts.join("\n\n") || String(meta.answer || meta.summary || meta.final_text || "");
    const promptText = String(meta.prompt || meta.user_message || "");
    const touchedFiles = processParts
      .map((p) => p.file_path)
      .filter((p): p is string => Boolean(p && p.trim()));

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
      role: "assistant",
      content: summaryText,
      ts: turn.updated_at || turn.created_at || "",
      state: String(turn.state || "completed"),
      backend: turn.backend,
      model: String(meta.model || ""),
      parts: processParts,
      usage: meta.usage as Record<string, unknown> | undefined,
      checkpointId: checkpointByTurn.get(turn.turn_id),
      touchedFiles: Array.from(new Set(touchedFiles)),
      errorMessage: String(turn.terminal_reason || meta.error || turnRec.error_message || ""),
    });
  }

  const merged = [...out, ...localDividers, ...optimisticTurns];
  merged.sort((a, b) => String(a.ts || "").localeCompare(String(b.ts || "")));
  return merged;
}
