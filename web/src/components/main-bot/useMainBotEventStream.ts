import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { onStreamResume, RECENT_EVENT_LIMIT } from "../../app/projectStreamResume";
import { serialRefresh } from "../../app/serialRefresh";
import { getWebChatRuntime } from "../../api/client";
import type { RecentEvent, WebChatRuntime } from "../../api/types";
import { applyLiveStreamEvent, type LiveStreamOverlay } from "./turnProjection";

// Refresh the server queue on return. An old thread's late write must not supersede a newer read.
export function useChatRuntime(projectId: string, conversationId: string, threadId: string,
  checkoutId: string | undefined, clearOptimistic: (empty: []) => void, boundaryId?: string) {
  const scope = JSON.stringify([projectId, conversationId, threadId, checkoutId]);
  const [historySettled, setHistorySettled] = useState(false);
  const [last, setLast] = useState<{ scope: string; data: WebChatRuntime }>();
  const latest = useRef(scope);
  latest.current = scope;
  const revision = useRef(0);
  // Ordinary turn polls must not replay the project event log.
  const historyScope = useRef("");
  const historyTurn = useRef<string | undefined>(undefined);
  const isCurrent = useCallback(() => latest.current === scope, [scope]);
  const runtime = last?.scope === scope ? last.data : null;
  const loadRuntime = useCallback(async () => {
    if (!projectId || !threadId || !isCurrent()) return;
    const request = ++revision.current;
    try {
      const data = await getWebChatRuntime(projectId, {
        conversationId, threadId, surface: "kanban_agent", checkoutId,
        includeContextDividers: historyScope.current !== scope,
      });
      if (request !== revision.current || !isCurrent() || (data.project_id && data.project_id !== projectId)
        || (data.conversation_id && data.conversation_id !== conversationId)
        || (data.thread_id && data.thread_id !== threadId)
        || (checkoutId && data.checkout_id && data.checkout_id !== checkoutId)) return;
      if (data.context_dividers) {
        historyScope.current = scope;
        historyTurn.current = data.turns.find(turn => turn.state === "completed")?.turn_id;
      }
      setLast(prev => ({
        scope, data: {
          ...data,
          context_dividers: data.context_dividers ?? (prev?.scope === scope ? prev.data.context_dividers : []),
        },
      }));
      clearOptimistic([]);
    } catch {
      // Keep the last scoped projection while offline.
    } finally {
      if (isCurrent() && request === revision.current) setHistorySettled(true);
    }
  }, [projectId, threadId, conversationId, checkoutId, scope, clearOptimistic, isCurrent]);

  const reloadHistory = useCallback(() => {
    if (!isCurrent()) return;
    historyScope.current = "";
    return loadRuntime();
  }, [isCurrent, loadRuntime]);

  // A completed reply can confirm a handoff even when its event is outside the live feed.
  const completed = runtime?.turns.find(turn => turn.state === "completed")?.turn_id;
  useEffect(() => {
    if (completed && historyScope.current === scope && completed !== historyTurn.current) void reloadHistory();
  }, [completed, scope, reloadHistory]);

  useEffect(() => {
    void reloadHistory();
    window.addEventListener("online", reloadHistory);
    window.addEventListener("focus", reloadHistory);
    return () => {
      window.removeEventListener("online", reloadHistory);
      window.removeEventListener("focus", reloadHistory);
    };
  }, [reloadHistory, boundaryId]);
  return { runtime, loadRuntime, reloadHistory, isCurrent, historySettled };
}

interface UseMainBotEventStreamParams {
  projectId: string;
  events: RecentEvent[];
  effectiveThreadId: string;
  hasActiveRun?: boolean;
  onRefreshCore: () => Promise<void>;
  onRefreshArtifacts: () => void;
}

function eventDedupKey(ev: RecentEvent): string {
  if (ev.id) return String(ev.id);
  const p = (ev.payload && typeof ev.payload === "object"
    ? ev.payload
    : {}) as Record<string, unknown>;
  return `${ev.seq ?? ""}:${ev.type}:${ev.ts || ""}:${String(p.turn_id || "")}:${String(p.delta_seq ?? p.seq ?? "")}:${String(p.delta || p.content || "").slice(0, 24)}`;
}

export function useMainBotEventStream({
  projectId, events,
  effectiveThreadId,
  hasActiveRun = false,
  onRefreshCore,
  onRefreshArtifacts,
}: UseMainBotEventStreamParams) {
  const [liveStream, setLiveStream] = useState<LiveStreamOverlay | null>(null);
  const seenKeysRef = useRef<Set<string>>(new Set());
  const prevActiveRef = useRef<boolean>(hasActiveRun);

  useEffect(() => {
    setLiveStream(null);
  }, [effectiveThreadId]);

  useEffect(() => {
    if (prevActiveRef.current && !hasActiveRun) {
      setLiveStream(null);
      onRefreshArtifacts();
    }
    prevActiveRef.current = hasActiveRun;
  }, [hasActiveRun, onRefreshArtifacts]);

  const callbacks = useRef({ onRefreshCore, onRefreshArtifacts });
  callbacks.current = { onRefreshCore, onRefreshArtifacts };
  const feed = useMemo(() => {
    let timer: number | undefined;
    let artifacts = false;
    let active = false;
    const queue = serialRefresh(async () => {
      if (!active) return;
      if (artifacts) callbacks.current.onRefreshArtifacts();
      artifacts = false;
      await callbacks.current.onRefreshCore();
    });
    return {
      connect() {
        active = true;
        return () => {
          active = false;
          window.clearTimeout(timer);
          timer = undefined;
        };
      },
      schedule(withArtifacts: boolean) {
        artifacts ||= withArtifacts;
        if (timer !== undefined) return;
        // The selected thread owns this deadline, independent of subsequent events.
        timer = window.setTimeout(() => {
          timer = undefined;
          void queue.refresh();
        }, 100);
      },
      poll: queue.poll,
    };
  }, [effectiveThreadId]);
  useEffect(feed.connect, [feed]);
  useEffect(() => onStreamResume(projectId, () => feed.schedule(true)), [projectId, feed]);

  useEffect(() => {
    if (!hasActiveRun) return;
    const id = window.setInterval(() => {
      if (!document.hidden) void feed.poll();
    }, 1800);
    return () => window.clearInterval(id);
  }, [hasActiveRun, feed]);

  useEffect(() => {
    if (!events.length) return;
    const unseen: RecentEvent[] = [];
    for (let i = 0; i < events.length; i += 1) {
      const ev = events[i];
      const key = eventDedupKey(ev);
      if (seenKeysRef.current.has(key)) break;
      unseen.push(ev);
    }
    if (!unseen.length) return;
    for (const ev of unseen) {
      seenKeysRef.current.add(eventDedupKey(ev));
    }
    if (seenKeysRef.current.size > 400) {
      seenKeysRef.current = new Set(Array.from(seenKeysRef.current).slice(-200));
    }

    const chronological = [...unseen].reverse();
    // A full replacement of the bounded stream may have evicted a reply.
    let shouldRefreshCore = unseen.length === RECENT_EVENT_LIMIT;
    let shouldRefreshArtifacts = shouldRefreshCore;
    for (const ev of chronological) {
      const t = String(ev.type || "");
      if (
        t === "kanban.agent.turn.delta"
        || t === "kanban.agent.message.delta"
        || t === "kanban.agent.reply"
        || t === "kanban.agent.turn.completed"
        || t === "kanban.agent.message.completed"
        || t === "kanban.agent.turn.failed"
        || t === "agent.session.run.completed"
        || t === "agent.session.run.failed"
        || t === "agent.session.run.cancelled"
      ) {
        setLiveStream((cur) => applyLiveStreamEvent(cur, ev, effectiveThreadId));
      }
      if (
        !t.endsWith(".delta")
        && (t.startsWith("kanban.agent.")
          || t.startsWith("agent.session.")
          || t.startsWith("webchat.")
          || t.startsWith("operator.action.")
          || t.startsWith("workflow.")
          || t.startsWith("task."))
      ) {
        shouldRefreshCore = true;
        if (t.endsWith(".completed") || t.endsWith(".reply") || t.includes("rewound")) {
          shouldRefreshArtifacts = true;
        }
      }
    }
    if (shouldRefreshCore) feed.schedule(shouldRefreshArtifacts);
  }, [events, effectiveThreadId, feed]);

  const clearLiveStream = useCallback(() => setLiveStream(null), []);

  return {
    liveStream,
    clearLiveStream,
  };
}
