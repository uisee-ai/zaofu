import { useCallback, useEffect, useRef, useState } from "react";
import type { RecentEvent } from "../../api/types";
import { applyLiveStreamEvent, type LiveStreamOverlay } from "./turnProjection";

interface UseMainBotEventStreamParams {
  events: RecentEvent[];
  effectiveThreadId: string;
  onRefreshCore: () => void;
  onRefreshArtifacts: () => void;
}

export function useMainBotEventStream({
  events,
  effectiveThreadId,
  onRefreshCore,
  onRefreshArtifacts,
}: UseMainBotEventStreamParams) {
  const [liveStream, setLiveStream] = useState<LiveStreamOverlay | null>(null);
  const seenKeysRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    setLiveStream(null);
  }, [effectiveThreadId]);

  useEffect(() => {
    if (!events.length) return;
    const unseen: RecentEvent[] = [];
    for (let i = 0; i < Math.min(events.length, 24); i += 1) {
      const ev = events[i];
      const key = String(ev.id || `${ev.seq ?? ""}:${ev.type}:${ev.ts || ""}:${i}`);
      if (seenKeysRef.current.has(key)) break;
      unseen.push(ev);
    }
    if (!unseen.length) return;
    for (const ev of unseen) {
      seenKeysRef.current.add(String(ev.id || `${ev.seq ?? ""}:${ev.type}:${ev.ts || ""}`));
    }
    if (seenKeysRef.current.size > 400) {
      seenKeysRef.current = new Set(Array.from(seenKeysRef.current).slice(-200));
    }

    const chronological = [...unseen].reverse();
    let shouldRefreshCore = false;
    let shouldRefreshArtifacts = false;
    for (const ev of chronological) {
      const t = String(ev.type || "");
      if (
        t === "kanban.agent.turn.delta"
        || t === "kanban.agent.message.delta"
        || t === "agent.session.part.delta"
        || t === "kanban.agent.reply"
        || t === "kanban.agent.turn.completed"
        || t === "kanban.agent.turn.failed"
        || t === "agent.session.run.cancelled"
      ) {
        setLiveStream((cur) => applyLiveStreamEvent(cur, ev, effectiveThreadId));
      }
      if (
        !t.endsWith(".delta")
        && (t.startsWith("kanban.agent.")
          || t.startsWith("agent.session.")
          || t.startsWith("webchat.")
          || t.startsWith("task."))
      ) {
        shouldRefreshCore = true;
        if (t.endsWith(".completed") || t.endsWith(".reply") || t.includes("rewound")) {
          shouldRefreshArtifacts = true;
        }
      }
    }
    if (!shouldRefreshCore) return;
    const timer = window.setTimeout(() => {
      onRefreshCore();
      if (shouldRefreshArtifacts) onRefreshArtifacts();
    }, 220);
    return () => window.clearTimeout(timer);
  }, [events, effectiveThreadId, onRefreshCore, onRefreshArtifacts]);

  const clearLiveStream = useCallback(() => setLiveStream(null), []);

  return {
    liveStream,
    clearLiveStream,
  };
}
